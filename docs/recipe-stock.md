# Recipe stock: ingredients come out when the shift closes

Menu dishes are usually **non-stock items**: nobody keeps "Chicken Curry" on a
shelf. ERPNext takes only stock items out of the warehouse when a shift's
invoices are consolidated, so on its own it never uses up the ingredients a
dish is made from. Stock only ever goes up, through purchases.

URY can use each dish's **recipe** (its default BOM) to take the ingredients
out instead.

## What happens

1. Waiters take orders and the kitchen cooks: nothing moves in stock yet.
2. The cashier takes payment.
3. When the shift is **closed** (POS Closing Entry submitted), URY adds up
   every dish paid in that shift, multiplies each by its recipe and posts
   **one Material Issue Stock Entry** for all the ingredients:
   - from the profile's **Ingredients Warehouse**;
   - valued at the ingredients' cost;
   - charged to the company's **Default Cost of Goods Sold** account;
   - linked to the closing entry (field "POS Closing Entry" on the Stock
     Entry).

Details:
- **Returns** made in the same shift are subtracted.
- **Unpaid or cancelled orders** use nothing.
- **Stock items sold as they are** (a bottled soda) are left to ERPNext, which
  already takes them out at closing.
- **A recipe line that is itself a non-stock item with a recipe** (a sauce
  made fresh) is broken down into its own ingredients. A stock item in a
  recipe is taken as it is.
- **Units that must be whole numbers** (UOM "Must be Whole Number", e.g. Nos)
  are rounded up for the shift's total.
- **Cancelling the closing entry** cancels its Stock Entry.

## If there isn't enough stock

The closing still goes through. The Stock Entry is saved as a **draft**, the
cashier sees an orange message, and a comment on the closing entry says why
(for example, an ingredient short in the warehouse). Receive the missing stock
or correct the quantities, then submit the draft.

## Setting it up

1. Every dish needs a **default, submitted BOM** (Item > Manufacturing, or the
   BOM list). Its quantity is how many portions the recipe makes.
2. In the **POS Profile**, next to Warehouse:
   - tick **Deduct Recipe Ingredients at Closing**;
   - set the **Ingredients Warehouse** (the kitchen store). Leave it blank to
     use the profile's own warehouse.
3. Make sure the ingredients have stock in that warehouse: an opening Stock
   Reconciliation, then Purchase Receipts. Negative stock stays off, so a
   shortage shows up as a draft instead of wrong figures.

It is off by default.

## Checking stock

- **Stock Balance** report, filtered to the Ingredients Warehouse: what should
  be on the shelf.
- **Stock Ledger**: every receipt and every shift's usage.
- A physical count entered as a **Stock Reconciliation** shows the gap
  between what the recipes used and what is really left: wastage, portions
  bigger than the recipe, or loss.
