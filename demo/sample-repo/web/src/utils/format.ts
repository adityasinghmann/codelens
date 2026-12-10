/** Format a number of dollars for display: 1234.5 -> "$1,234.50". */
export function formatCurrency(amount: number, currency = 'USD', locale = 'en-US'): string {
    return new Intl.NumberFormat(locale, { style: 'currency', currency }).format(amount);
}

/** "3 minutes ago" style relative times for order history. */
export function timeAgo(date: Date, now = new Date()): string {
    const seconds = Math.round((now.getTime() - date.getTime()) / 1000);
    if (seconds < 60) { return 'just now'; }
    if (seconds < 3600) { return `${Math.floor(seconds / 60)} minutes ago`; }
    if (seconds < 86400) { return `${Math.floor(seconds / 3600)} hours ago`; }
    return `${Math.floor(seconds / 86400)} days ago`;
}
