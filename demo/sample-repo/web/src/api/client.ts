/** HTTP client for the orders API, with retries for flaky networks. */

export interface RequestOptions {
    retries?: number;
    timeoutMs?: number;
    token?: string;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * fetch() that retries network errors and 5xx responses with exponential
 * backoff. 4xx responses are the caller's fault and are returned as-is.
 */
export async function fetchWithRetry(url: string, init: RequestInit = {}, options: RequestOptions = {}): Promise<Response> {
    const retries = options.retries ?? 3;
    for (let attempt = 0; ; attempt++) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? 8000);
        try {
            const res = await fetch(url, { ...init, signal: controller.signal });
            if (res.status < 500 || attempt >= retries) {
                return res;
            }
        } catch (err) {
            if (attempt >= retries) { throw err; }
        } finally {
            clearTimeout(timer);
        }
        await sleep(200 * 2 ** attempt + Math.random() * 100);
    }
}

export class ApiClient {
    constructor(private readonly baseUrl: string, private token?: string) {}

    setToken(token: string) {
        this.token = token;
    }

    async getOrders(page = 1) {
        const res = await fetchWithRetry(`${this.baseUrl}/orders?page=${page}`, { headers: this.headers() });
        return res.json();
    }

    async createOrder(items: { sku: string; quantity: number }[], paymentToken: string, coupon?: string) {
        const res = await fetchWithRetry(`${this.baseUrl}/orders`, {
            method: 'POST',
            headers: { ...this.headers(), 'Content-Type': 'application/json' },
            body: JSON.stringify({ items, payment_token: paymentToken, coupon }),
        });
        if (!res.ok) { throw new Error(`Order failed: ${res.status}`); }
        return res.json();
    }

    private headers(): Record<string, string> {
        return this.token ? { Authorization: `Bearer ${this.token}` } : {};
    }
}
