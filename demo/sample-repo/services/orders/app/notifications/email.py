import smtplib
from email.message import EmailMessage

from ..config import load_settings


def send_order_confirmation(order) -> None:
    """Email the customer a receipt after a successful order."""
    msg = EmailMessage()
    msg["Subject"] = f"Your order {order.id[:8]} is confirmed"
    msg["To"] = f"{order.customer_id}@customers.example"
    msg.set_content(f"Thanks! Total: {order.total()}")
    with smtplib.SMTP(load_settings().smtp_host) as smtp:
        smtp.send_message(msg)
