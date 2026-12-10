/**
 * Typed client for the CodeLens backend.
 *
 * Every HTTP call the extension makes goes through here, so the base URL,
 * timeouts and error shaping are defined once. Requests come from the
 * extension host, not the webview: they carry no Origin header, and the
 * webview never talks to the network directly.
 */
import * as http from 'http';
import axios, { AxiosError } from 'axios';
import { apiUrl } from './config';
import { SseParser, parseJsonEvent } from './sseParser';
import {
    ExplainRequest, ExplainResponse, HealthResponse, IndexEvent, IndexRequest, QueryRequest,
    QueryResponse, RepositoriesResponse, StatusResponse, SuggestResponse,
} from './apiTypes';
import { log } from './logger';

/** An error with the backend's own `detail` message when it sent one. */
export class ApiError extends Error {
    constructor(message: string, public readonly status?: number) {
        super(message);
        this.name = 'ApiError';
    }
}

function shape(err: unknown, what: string): ApiError {
    const ax = err as AxiosError<{ detail?: string; error?: string }>;
    if (ax && ax.isAxiosError) {
        const detail = ax.response?.data?.detail ?? ax.response?.data?.error;
        if (ax.response) {
            return new ApiError(`${what} failed (HTTP ${ax.response.status}): ${detail ?? ax.message}`,
                ax.response.status);
        }
        return new ApiError(`Could not reach the CodeLens backend at ${apiUrl()} (${ax.code ?? ax.message}).`);
    }
    return new ApiError(`${what} failed: ${err instanceof Error ? err.message : String(err)}`);
}

async function get<T>(path: string, what: string, timeout = 10000, params?: object): Promise<T> {
    try {
        return (await axios.get<T>(`${apiUrl()}${path}`, { timeout, params })).data;
    } catch (err) {
        throw shape(err, what);
    }
}

async function post<T>(path: string, body: object, what: string, timeout = 30000): Promise<T> {
    try {
        return (await axios.post<T>(`${apiUrl()}${path}`, body, { timeout })).data;
    } catch (err) {
        throw shape(err, what);
    }
}

export const api = {
    health: () => get<HealthResponse>('/health', 'Health check', 5000),
    status: () => get<StatusResponse>('/status', 'Status', 5000),
    repositories: () => get<RepositoriesResponse>('/repositories', 'Listing repositories'),
    suggest: (repoPath: string) => get<SuggestResponse>('/suggest', 'Suggestions', 5000, { repo_path: repoPath }),
    query: (body: QueryRequest) => post<QueryResponse>('/query', body, 'Search'),
    // A local chat model can take a while on CPU.
    explain: (body: ExplainRequest) => post<ExplainResponse>('/explain', body, 'Explain', 180000),
    cancelIndex: (repoPath: string) => post<{ cancelled: boolean }>('/index/cancel', { repo_path: repoPath }, 'Cancel'),
    clear: (repoPath: string) => post<{ cleared: boolean }>('/clear', { repo_path: repoPath }, 'Clearing the index'),
    clearAll: () => post<{ cleared: boolean }>('/clear_all', {}, 'Clearing all data'),
};

export interface IndexHandlers {
    onEvent: (event: IndexEvent) => void;
    /** Called once: with no argument on a clean finish, or with an error message. */
    onDone: (error?: string) => void;
}

export interface IndexHandle {
    /** Abort the stream. The backend notices the hang-up and stops at the next file. */
    abort: () => void;
}

/**
 * POST /index and consume its Server-Sent Events.
 *
 * Uses Node's http module directly so the response can be consumed as a
 * stream; the buffered SseParser handles events split across TCP chunks.
 */
export function streamIndex(body: IndexRequest, handlers: IndexHandlers): IndexHandle {
    const payload = JSON.stringify(body);
    const parser = new SseParser();
    let finished = false;
    let sawTerminal = false;
    let aborted = false;

    const done = (error?: string) => {
        if (finished) { return; }
        finished = true;
        handlers.onDone(error);
    };
    const dispatch = (events: ReturnType<SseParser['push']>) => {
        for (const event of events) {
            const parsed = parseJsonEvent<IndexEvent>(event);
            if ('failure' in parsed) {
                // A backend bug: log it rather than swallow it silently.
                log.error(`Discarding malformed index event (${parsed.failure.error}): ${parsed.failure.data}`);
                continue;
            }
            if (parsed.value.type === 'complete' || parsed.value.type === 'cancelled') {
                sawTerminal = true;
            }
            handlers.onEvent(parsed.value);
        }
    };

    const req = http.request(`${apiUrl()}/index`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) },
    }, (res) => {
        res.setEncoding('utf-8');
        if (res.statusCode && (res.statusCode < 200 || res.statusCode >= 300)) {
            let text = '';
            res.on('data', (c) => { text += c; });
            res.on('end', () => {
                let detail = text.trim();
                try {
                    const parsed = JSON.parse(text);
                    detail = parsed.detail ?? parsed.error ?? detail;
                } catch { /* not JSON */ }
                done(`Indexing failed (HTTP ${res.statusCode}): ${detail || 'no detail returned'}`);
            });
            return;
        }
        res.on('data', (chunk) => dispatch(parser.push(chunk)));
        res.on('end', () => {
            dispatch(parser.flush());
            if (aborted) {
                done();
            } else if (!sawTerminal) {
                done('The indexing stream ended before the backend reported completion. The index may be incomplete - try re-indexing.');
            } else {
                done();
            }
        });
        res.on('error', (err) => done(aborted ? undefined : `The indexing stream failed: ${err.message}`));
    });
    req.on('error', (err) => done(aborted ? undefined : `Could not reach the CodeLens backend at ${apiUrl()}: ${err.message}`));
    req.write(payload);
    req.end();

    return {
        abort: () => {
            aborted = true;
            req.destroy();
            done();
        },
    };
}
