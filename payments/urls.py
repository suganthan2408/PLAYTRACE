from django.urls import path

from payments import views

app_name = "payments"

urlpatterns = [
    path("games/<slug:slug>/checkout/", views.create_order, name="create_order"),
    path("transactions/<int:transaction_id>/verify/", views.verify_payment, name="verify"),
    path("transactions/<int:transaction_id>/failure/", views.payment_failure, name="failure"),
    path("transactions/<int:transaction_id>/cancel/", views.cancel_checkout, name="cancel"),
    path("transactions/<int:transaction_id>/callback/", views.redirect_callback, name="redirect_callback"),
    path("transactions/<int:transaction_id>/", views.payment_result, name="result"),
    path("transactions/<int:transaction_id>/receipt.pdf", views.payment_receipt, name="receipt"),
    path("history/", views.purchase_history, name="history"),
    path("webhook/", views.razorpay_webhook, name="webhook"),
]
