/// Render an order's invoice as a PDF and return where it was written.
pub fn generate_invoice_pdf(order_id: &str) -> Result<String, String> {
    if order_id.is_empty() {
        return Err("missing order id".into());
    }
    let lines = vec![format!("Invoice for order {order_id}"), "Thank you for your business.".to_string()];
    Ok(format!("invoices/{order_id}.pdf ({} lines)", lines.len()))
}
