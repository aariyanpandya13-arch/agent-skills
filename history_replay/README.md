# Synthetic history replay

Offline synthetic research only. The replay starts from a caller-supplied, named opening inventory and applies chronological, contiguous BUY/SELL fills to compare ending quantities. Input completeness, opening anchor, identity, ordering and provenance are **caller assertions**, not authenticated facts. Fees, FX, splits, transfers, broker pagination and broker corrections are not modeled. Results never authorize an order and do not verify a broker account.

The existing shadow runner still rejects any executed history. This separate model does not relax that gate or demonstrate that real Trading 212 history can safely be replayed. A protected, independently anchored ledger, supported broker semantics, authenticated account state, controls against bypass, a stop solution, and explicit approval remain necessary before execution.
