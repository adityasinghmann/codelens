import { addItem, cartTotal, removeItem } from '../src/state/cart';

test('adding the same sku twice merges quantities', () => {
    const one = addItem([], { sku: 'a', name: 'A', unitPrice: 5, quantity: 1 });
    const two = addItem(one, { sku: 'a', name: 'A', unitPrice: 5, quantity: 2 });
    expect(two).toHaveLength(1);
    expect(cartTotal(two)).toBe(15);
    expect(removeItem(two, 'a')).toEqual([]);
});
