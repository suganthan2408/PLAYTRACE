(() => {
  function init() {
    const dataNode = document.getElementById("razorpay-checkout-data");
    const button = document.getElementById("open-razorpay-checkout");
    const form = document.getElementById("razorpay-checkout-form");
    const status = document.getElementById("checkout-status");
    if (!dataNode || !button || !form || !status) return;

    const checkout = JSON.parse(dataNode.textContent);
    const csrfToken = form.querySelector("[name=csrfmiddlewaretoken]").value;

    function showStatus(message) {
      status.textContent = message;
      status.classList.remove("d-none");
    }

    button.addEventListener("click", () => {
      if (!window.Razorpay) {
        showStatus("Razorpay Checkout could not be loaded. No payment was made.");
        return;
      }

      button.disabled = true;
      button.textContent = "Opening Razorpay…";

      // redirect: true — Razorpay redirects user to their hosted checkout page
      // and POSTs back to callback_url. No popup, no iframe. Works everywhere.
      const options = {
        key: checkout.key,
        amount: checkout.amount,
        currency: checkout.currency,
        name: checkout.name,
        description: checkout.description,
        order_id: checkout.order_id,
        redirect: true,
        callback_url: checkout.callback_url,
        modal: {
          ondismiss: () => {
            button.disabled = false;
            button.textContent = "Continue to Razorpay Checkout";
          },
        },
        theme: { color: "#635bff" },
      };

      const rzp = new window.Razorpay(options);
      rzp.open();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
