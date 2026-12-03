# Stores, inventory and procurement

Three stores hold the resort's stock. Each serves its own sections, and every item that leaves a store is charged
to the department of the section that drew it.

| Store | Sections it serves | Ledger stock account |
| --- | --- | --- |
| Central Store | Rock Restaurant, Cilantro, Club House Main, Club House Secondary | 1700 |
| Maintenance Store | Maintenance | 1701 |
| Housekeeping Store | Housekeeping (rooms), Laundry | 1702 |

## Who does what

| Role | Can |
| --- | --- |
| Storekeeper (`stores`) | Raise purchase requests, receive deliveries, release approved requisitions, transfer between stores, count stock, record opening stock, set reorder levels, add items |
| Procurement (`procurement`) | Keep suppliers, turn approved requests into purchase orders, cancel orders |
| Manager / Admin | Approve purchase requests, purchase orders, requisitions and stock counts |
| Outlet staff, Housekeeping, Maintenance | Raise requisitions for their own sections and follow them |
| Finance | Sees everything, changes nothing |

Nobody approves their own request, order or count: a second manager must.

## The flows

**Buying** (stock comes in)
1. The storekeeper raises a **purchase request** (PR) with estimated prices, usually from the low-stock list.
2. A manager **approves** or rejects it (a rejection needs a reason).
3. Procurement turns the approved PR into a **purchase order** (PO) with the supplier and the agreed prices
   before VAT. A manager approves the PO, then it is printed or sent to the supplier.
4. When goods arrive, the storekeeper opens the PO and records what was delivered, with the supplier's delivery
   note number. This is the **goods received note** (GRN). Part deliveries are fine; the PO stays open until
   everything arrives. Nobody can receive more than was ordered.

**Issuing** (stock goes out)
1. A section (kitchen, housekeeping, maintenance…) raises a **requisition** (SR).
2. A manager approves it and can reduce the quantities.
3. The storekeeper **releases** the items. The page shows what is on the shelf; nothing can be released beyond
   what was approved or what is in stock. Print the issue note for the receiver to sign.

**Other movements**
* **Transfer** between stores (e.g. bottled water from Central to Housekeeping for minibars): immediate, recorded.
* **Stock count**: the storekeeper starts a count (the system freezes its quantities and hides them on the
  count sheet), counts the shelves and enters the numbers. A manager approves; differences adjust the stock.
* **Opening stock**: for go-live only, what is on the shelves and what each unit cost.

## Costing

Weighted average cost per store: each delivery adds its quantity and value; each issue takes value at the
current average. When the last unit leaves, all remaining value leaves with it, so the books never drift from
the shelves. Every movement is on the item's **bin card** (click an item in a store).

## Accounts (StaySuite Ledger)

The stores' day goes to StaySuite Ledger in the same day package the manager sends at end of day:

| Movement | Debit | Credit |
| --- | --- | --- |
| Goods received | Stock of that store (1700/1701/1702) | 2410 Goods received, not yet invoiced |
| Issue to a section | Expense by item category, on the section's department | Stock |
| Transfer | Stock of the receiving store | Stock of the sending store |
| Count shortage (surplus is the reverse) | 7950 Stock losses, on the store's department | Stock |
| Opening stock | Stock | 3900 Opening balance suspense |

Issue expense accounts by category: food 5000, beverages 5010, cleaning 7200, guest amenities 7300, linen
7310, spare parts 7100, stationery 7620, anything else 7990. Finance can change these on **HMS mappings**.

When the supplier's invoice arrives, accounts payable opens **Bills → Goods received, not yet invoiced**,
picks the delivery and enters the invoice (number, date, amount before VAT, VAT). On approval by a second
person the bill clears the delivery's value from 2410, puts any price difference on 7960 Purchase price
differences, and adds input VAT. The supplier is then paid through the normal payment approvals.

After posting a day, the ledger compares each store's stock account with the stores' own value and reports
any difference, the same way it checks the guest ledger.

**Keep supplier names the same** in the PMS (procurement) and in the ledger, so the ledger can preselect the
supplier for each delivery.

## Things to set before go-live

1. Items list with units and categories (Stores → Items & suppliers).
2. Opening stock for every store, counted on the go-live day.
3. Reorder levels for the items that matter.
4. Suppliers, in both systems.
5. Staff accounts for the storekeeper(s), procurement officer and maintenance supervisor (Staff page).
