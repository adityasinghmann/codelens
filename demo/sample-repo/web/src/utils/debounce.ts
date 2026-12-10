/** Call fn only after `wait` ms have passed without another call. */
export function debounce<A extends unknown[]>(fn: (...args: A) => void, wait: number) {
    let timer: ReturnType<typeof setTimeout> | undefined;
    return (...args: A) => {
        if (timer) { clearTimeout(timer); }
        timer = setTimeout(() => fn(...args), wait);
    };
}
