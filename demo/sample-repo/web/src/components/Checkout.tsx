import { ApiClient } from '../api/client';
import { Cart, cartTotal } from '../state/cart';
import { formatCurrency } from '../utils/format';

/** Checkout form: shows the total, takes a coupon, places the order. */
export function Checkout({ cart, api, paymentToken }: { cart: Cart; api: ApiClient; paymentToken: string }) {
    async function placeOrder(coupon?: string) {
        const items = cart.map((i) => ({ sku: i.sku, quantity: i.quantity }));
        return api.createOrder(items, paymentToken, coupon);
    }
    return (
        <form onSubmit={(e) => { e.preventDefault(); void placeOrder(); }}>
            <p>Total: {formatCurrency(cartTotal(cart))}</p>
            <input name="coupon" placeholder="Coupon code" />
            <button type="submit">Place order</button>
        </form>
    );
}
