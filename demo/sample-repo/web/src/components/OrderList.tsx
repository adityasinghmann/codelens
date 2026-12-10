import { formatCurrency, timeAgo } from '../utils/format';

export interface OrderRow {
    id: string;
    status: string;
    total: number;
    createdAt: string;
}

/** The customer's order history, newest first. */
export function OrderList({ orders }: { orders: OrderRow[] }) {
    if (!orders.length) {
        return <p className="empty">No orders yet.</p>;
    }
    return (
        <ul className="orders">
            {orders.map((o) => (
                <li key={o.id}>
                    <span className="id">#{o.id.slice(0, 8)}</span>
                    <span className={`status ${o.status}`}>{o.status}</span>
                    <span>{formatCurrency(o.total)}</span>
                    <time>{timeAgo(new Date(o.createdAt))}</time>
                </li>
            ))}
        </ul>
    );
}
