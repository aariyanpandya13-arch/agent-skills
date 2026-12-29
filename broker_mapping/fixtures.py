"""Invented response-shaped values for offline tests; never actual account data."""
from decimal import Decimal as D

SYNTHETIC_ACCOUNT_SUMMARY = {
    "id": 987654321,
    "currency": "GBP",
    "cash": {"availableToTrade": D("500.00"), "inPies": 0,
             "reservedForOrders": D("0.00")},
    "investments": {"currentValue": D("125.50"),
                    "realizedProfitLoss": D("-1.25"),
                    "totalCost": D("120.00"),
                    "unrealizedProfitLoss": D("5.50")},
    "totalValue": D("125.50"),
}

SYNTHETIC_OPEN_POSITIONS = [{
    "averagePricePaid": D("120.00"),
    "createdAt": "2025-01-02T03:04:05Z",  # invented; kept as opaque text
    "currentPrice": D("125.50"),
    "instrument": {"currency": "USD", "isin": "US0378331005",
                   "name": "Synthetic Example Corp", "ticker": "AAPL_US_EQ"},
    "quantity": D("1.25"),
    "quantityAvailableForTrading": D("1.25"),
    "quantityInPies": D("0"),
    "walletImpact": {"currency": "GBP", "currentValue": D("125.50"),
                      "fxImpact": None, "totalCost": D("120.00"),
                      "unrealizedProfitLoss": D("5.50")},
}]
