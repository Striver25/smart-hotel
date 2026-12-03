# Website, loyalty, housekeeping, maintenance, laundry, HR, payroll and AI: user guide

These are the features on the IT manager's hotel ERP checklist, built into iVision StaySuite.

| Feature wanted | In StaySuite | Where |
| --- | --- | --- |
| Website + booking engine + hotel ERP | Public website with rooms, dining, golf, spa, gym and venues; online booking with live availability and rates; the PMS behind it | `/site`, `/book` |
| AI concierge, day and night | Guest app "Ask" tab: answers from live resort data and the guest's own stay; logs requests for the room | Guest app → Ask |
| Account for every stay, bill and loyalty points | Guest app per stay (bill, Wi-Fi, requests), guest profiles; points earned at check-out and used on a later bill | Guest app, Guests, booking page |
| Room calendar, who is in which room night by night | Tape chart by block, 7 to 31 nights, occupancy per night, bookings not yet in a room | Calendar |
| Housekeeping daily plan on their phones | Plan built each morning, shared between attendants, Start/Done on the phone; inspected by the supervisor | Housekeeping |
| Maintenance, laundry, stock and restaurant connected | Maintenance jobs (guest app requests arrive by themselves, rooms taken out of order and back to housekeeping); guest laundry charged to the bill; stores and F&B as before | Maintenance, Laundry, Stores, F&B |
| HR: every staff file, contracts and leave | Staff files with pay, bank, pension and tax details; contracts with end-date alerts; leave with balances and approval | HR |
| Staff clock, late arrival and no-shows flagged | PIN kiosk; rota by week; late and no-show flags and a monthly lateness report | HR → Rota, Clock & lateness; `/clock` |
| Payroll with tax and pension | Monthly payroll: PAYE (2026 bands), 8% / 10% pension, unpaid leave; payslips, bank and remittance CSVs; posted to the ledger | HR → Payroll |
| Owners' view: profit and loss by branch every month | Departmental P&L month by month, GOP and net profit, best department | StaySuite Ledger → Reports → Owners' view |
| Analytics: occupancy, revenue, best rooms | Period comparison plus best room types and top rooms | Reports → Analytics |
| A daily report on WhatsApp | Morning summary sent at 07:00, or shared from the Reports page | Reports |
| Team AI assistant ("how much did we make this month, which room is clean") | "✦ Ask" in the top bar for every staff member; answers from live data by role | ✦ Ask |

## Website and online booking
Guests pick dates and guests, see what is free with the total price, and enter their name, phone and requests. The
booking is **tentative**, held for the usual hold time; the confirmation page shows the deposit (one night) and the
bank details. It appears in Bookings (source "website") and in the front desk's 🔔 until the deposit is recorded.

## Loyalty points
At check-out the guest earns 1 point per ₦1,000 spent (setting). Points show on the booking page, the guest profile
and the guest app bill. To use them, open the booking of a checked-in guest and press **Use points on the bill**
(1 point = ₦10, setting). Managers can adjust points with a reason. Tiers: Silver, Gold (1,000 lifetime points),
Platinum (5,000). In the accounts, points used are a discount (4950).

## Room calendar
**Calendar** shows every room as a row and each night as a column: purple in house, green confirmed, amber tentative,
grey checked out. Click a stay to open the booking. The top row counts occupied rooms per night.

## Housekeeping on phones
1. The supervisor opens **Housekeeping**, presses **Build today's plan** (arrivals' rooms first, check-outs, vacant
   dirty rooms, stay-overs), then **Share unassigned rooms** among the attendants on duty, or assigns rooms one by one.
2. Each attendant signs in on their phone and sees **My rooms today**: **Start**, then **Done: room clean** (the room
   turns clean on the room board), or **Guest said no** for do-not-disturb.
3. The supervisor presses **Inspected** after checking a room.

## Maintenance
Anyone can **report a job** (room or place, priority) and, if needed, take the room **out of order**. Guests'
"something needs fixing" requests from the guest app become jobs automatically. Maintenance staff **Start**, then
**Done** with what was done; a blocked room goes back to housekeeping as dirty, and the guest's request closes.
Parts come from the Maintenance Store through a requisition.

## Laundry
Choose the guest's room, enter the pieces (express +50%) and **Receive**: the amount goes on the bill at once.
Mark **Ready**, then **Delivered**. The price list is a placeholder in `pms/app/services/operations.py`.

## HR
* **Staff files:** personal details, department, job, start date, monthly pay (basic, housing, transport, other),
  annual rent (tax relief), bank, PFA and RSA PIN, tax ID, PMS login, clock PIN; contracts and leave on the same page.
* **Leave:** request from the staff file; HR or a manager approves (never their own). Annual leave cannot exceed the
  entitlement; unpaid leave is deducted in payroll.
* **Rota:** one row per person, one cell per day, written `07:00-15:00`; **Copy last week** fills empty days.
* **Clock & lateness:** today's list (on time, late by how much, not in yet, no-show, on leave) and a lateness report
  for any period.

## Payroll
1. HR presses **Prepare** for the month: pay from the staff files, less approved unpaid leave and part months.
2. Check each line: gross, 8% employee pension, PAYE, net, and the 10% employer pension. Payslips print from each line.
3. A manager who did not prepare it **approves** it with the pay date. Download the **bank schedule** and the **PAYE &
   pension** schedule for the remittances.
4. On the pay date's day package the ledger gets salaries by department (6000), employer pension (6020), PAYE payable
   (2240), pension payable (2250) and net salaries payable (2260). Pay the net salaries and remittances from the bank
   in StaySuite Ledger as usual.

PAYE uses the Nigeria Tax Act 2025 bands from January 2026 (0% to ₦800,000, then 15%, 18%, 21%, 23%, 25%) after
pension and rent relief. **Confirm with the tax adviser before the first live run.**

## The AI assistant and concierge
* **Staff:** press **✦ Ask** and type a question: "How much have we made this month?", "Which rooms are clean in
  B2?", "Who arrives tomorrow?", "What is low in the stores?", "Who was late today?". It reads live data only and
  never changes anything. Revenue answers are for managers and finance; attendance for managers and HR.
* **Guests:** the **Ask** tab of the guest app, day and night: Wi-Fi, dining, spa, golf, the bill, check-out, and
  requests ("two extra towels") which go straight to the team.
* With the Claude API key set (docs/OPERATIONS.md, section 11) it understands free questions in any language; without
  it, it answers the common questions above from built-in rules.

## WhatsApp daily report
Reports shows the morning summary (occupancy, ADR, RevPAR, revenue by outlet, money in by method, arrivals,
departures, open requests) with **Share on WhatsApp**. With the WhatsApp Business API set up it is sent every morning
at 07:00 to the owners and managers.
