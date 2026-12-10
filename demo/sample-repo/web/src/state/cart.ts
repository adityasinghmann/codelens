/** Shopping cart state. Immutable updates so the UI can diff cheaply. */

export interface CartItem {
    sku: string;
    name: string;
    unitPrice: number;
    quantity: number;
}

export type Cart = readonly CartItem[];

export function addItem(cart: Cart, item: CartItem): Cart {
    const existing = cart.find((i) => i.sku === item.sku);
    if (existing) {
        return cart.map((i) => (i.sku === item.sku ? { ...i, quantity: i.quantity + item.quantity } : i));
    }
    return [...cart, item];
}

export function removeItem(cart: Cart, sku: string): Cart {
    return cart.filter((i) => i.sku !== sku);
}

/** Sum of price times quantity for everything in the cart. */
export function cartTotal(cart: Cart): number {
    return cart.reduce((sum, i) => sum + i.unitPrice * i.quantity, 0);
}
