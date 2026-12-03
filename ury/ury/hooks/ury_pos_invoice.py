import frappe
from contextlib import contextmanager
from datetime import datetime
from frappe.utils import flt, now_datetime, get_time, now, get_datetime
from ury.ury.doctype.ury_order.ury_order import release_merge_cluster_tables
from ury.ury.printing import copies


def before_insert(doc, method):
    pos_invoice_naming(doc, method)
    order_type_update(doc, method)
    restrict_existing_order(doc, method)


def validate(doc, method):
    validate_invoice(doc, method)
    validate_customer(doc, method)
    validate_price_list(doc, method)
    validate_table_reservation_lock(doc, method)
    copies.reset_if_changed(doc)


def before_submit(doc, method):
    calculate_and_set_times(doc, method)
    validate_invoice_print(doc, method)
    ro_reload_submit(doc, method)


def on_trash(doc, method):
    table_status_delete(doc, method)


def validate_invoice(doc, method):
    if doc.waiter == None or doc.waiter == "":
        doc.waiter = doc.modified_by
    if getattr(frappe.flags, "ury_bill_split", False):
        return
    remove_items = frappe.db.get_value("POS Profile", doc.pos_profile, "remove_items")
    
    if doc.invoice_printed == 1 and remove_items == 0:
        # Get the original items from db
        original_doc = frappe.get_doc("POS Invoice", doc.name)
        
        # Create dictionaries to store both quantities and names
        original_items = {
            item.item_code: {"qty": item.qty, "name": item.item_name} 
            for item in original_doc.items
        }
        current_items = {
            item.item_code: {"qty": item.qty, "name": item.item_name} 
            for item in doc.items
        }
          
        # Check for removed items
        removed_items = set(original_items.keys()) - set(current_items.keys())
        
        # Check for quantity reductions
        reduced_qty_items = []
        for item_code, item_data in original_items.items():
            if (item_code in current_items and 
                current_items[item_code]["qty"] < item_data["qty"]):
                reduced_qty_items.append(
                    f"{item_data['name']} (qty reduced from {item_data['qty']} "
                    f"to {current_items[item_code]['qty']})"
                )
        
        if removed_items or reduced_qty_items:
            error_msg = []
            if removed_items:
                removed_item_names = [
                    original_items[item_code]["name"] 
                    for item_code in removed_items
                ]
                error_msg.append(f"Removed items: {', '.join(removed_item_names)}")
            if reduced_qty_items:
                error_msg.append(f"Modified quantities: {', '.join(reduced_qty_items)}")
                
            frappe.throw(
                ("Cannot modify items after invoice is printed.\n{0}")
                .format("\n".join(error_msg))
            )


def validate_customer(doc, method):
    if doc.customer_name == None or doc.customer_name == "":
        frappe.throw(
            (" Failed to load data , Please Refresh the page ").format(
                doc.customer_name
            )
        )


def calculate_and_set_times(doc, method):
    doc.arrived_time = doc.creation

    if not doc.creation:
        return

    current_time = now_datetime()
    creation_time = get_datetime(doc.creation)

    if current_time and creation_time:
        time_difference = current_time - creation_time
        total_seconds = max(0, int(time_difference.total_seconds()))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)

        formatted_spend_time = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        doc.total_spend_time = formatted_spend_time


def validate_invoice_print(doc, method):
    # Check if the invoice has been printed
    invoice_printed = frappe.db.get_value("POS Invoice", doc.name, "invoice_printed")

    # If the invoice is associated with a restaurant table and hasn't been printed
    if doc.restaurant_table and invoice_printed == 0:
        frappe.throw(
            "Printing the invoice is mandatory before submitting. Please print the invoice."
        )


def table_status_delete(doc, method):
    if doc.restaurant_table:
        release_merge_cluster_tables(doc.restaurant_table, commit=False)


def pos_invoice_naming(doc, method):
    pos_profile = frappe.get_doc("POS Profile", doc.pos_profile)
    restaurant = pos_profile.restaurant

    if not doc.restaurant_table:
        doc.naming_series = frappe.db.get_value(
            "URY Restaurant", restaurant, "invoice_series_prefix"
        )
        
        if doc.order_type == "Aggregators":
            doc.naming_series = frappe.db.get_value(
                "URY Restaurant", restaurant, "aggregator_series_prefix"
            )
    


def order_type_update(doc, method):
    if doc.restaurant_table:
        if not doc.order_type:
            is_take_away = frappe.db.get_value(
                "URY Table", doc.restaurant_table, "is_take_away"
            )
            if is_take_away == 1:
                doc.order_type = "Take Away"
            else:
                doc.order_type = "Dine In"
    


# reload restaurant order page if submitted invoice is open there
def ro_reload_submit(doc, method):
    frappe.publish_realtime("reload_ro", {"name": doc.name})


def validate_price_list(doc, method):
        
    if doc.restaurant:
        
        if doc.restaurant_table:
            room = frappe.db.get_value("URY Table", doc.restaurant_table, "restaurant_room")
            menu_name = (
                frappe.db.get_value("URY Restaurant", doc.restaurant, "active_menu")
                if not frappe.db.get_value(
                    "URY Restaurant", doc.restaurant, "room_wise_menu"
                )
                else frappe.db.get_value(
                    "Menu for Room", {"parent": doc.restaurant, "room": room}, "menu"
                )
            )

            doc.selling_price_list = frappe.db.get_value(
                "Price List", dict(restaurant_menu=menu_name, enabled=1)
            )
        
        if doc.order_type == "Aggregators":
            price_list = frappe.db.get_value("Aggregator Settings",
                {"customer": doc.customer, "parent": doc.branch, "parenttype": "Branch"},
                "price_list",
                )
            
            if not price_list:
                frappe.throw(f"Price list for customer {doc.customer} in branch {doc.branch} not found in Aggregator Settings.")
                
            doc.selling_price_list = price_list
            
        else:
            menu_name = frappe.db.get_value("URY Restaurant", doc.restaurant, "active_menu") 

            doc.selling_price_list = frappe.db.get_value(
                "Price List", dict(restaurant_menu=menu_name, enabled=1)
            )
            

def restrict_existing_order(doc, event):
    if not doc.restaurant_table:
        return

    if getattr(frappe.flags, "ury_bill_split", False):
        return

    if doc.get("custom_split_from"):
        source = frappe.db.get_value(
            "POS Invoice",
            doc.custom_split_from,
            ["docstatus", "restaurant_table"],
            as_dict=True,
        )
        if (
            source
            and source.docstatus == 0
            and (source.restaurant_table or "") == (doc.restaurant_table or "")
        ):
            return

    # Enforce table reservation buffer lock check for Dine In orders
    if (doc.order_type or "Dine In") == "Dine In" and doc.restaurant_table:
        from ury.ury.api.table_reservation import check_table_reservation, parse_to_datetime
        active_res = check_table_reservation(doc.restaurant_table)
        if active_res and active_res.get("is_lock_window_active") and active_res.get("status") == "Confirmed":
            res_time_raw = active_res.get("reserved_at")
            formatted_res_time = ""
            if res_time_raw:
                try:
                    res_dt = parse_to_datetime(res_time_raw)
                    formatted_res_time = res_dt.strftime("%I:%M %p").lstrip("0")
                except Exception:
                    formatted_res_time = str(res_time_raw)
            frappe.throw(
                frappe._("Table {0} is reserved for {1}. Please choose another table.").format(
                    doc.restaurant_table, formatted_res_time
                )
            )

    # A table with an unpaid bill, printed or not, is taken until it's paid.
    first = first_unpaid_bill(doc.restaurant_table)
    if not first:
        return

    from ury.ury import roles

    waiter_name = (
        frappe.get_cached_value("User", first.waiter, "full_name") or first.waiter if first.waiter else None
    )
    # A second group at the same table, paying apart ("New bill on this
    # table", see ury_order.sync_order new_bill): only the waiter who took
    # the table, or a manager.
    if doc.flags.get("ury_new_table_bill"):
        if roles.can_add_table_bill(first.waiter):
            return
        frappe.throw(
            frappe._("Table {0} is {1}'s table. Only they, or a manager, can start a new bill on it.").format(
                doc.restaurant_table, waiter_name or frappe._("another waiter")
            ),
            frappe.PermissionError,
        )

    frappe.throw(
        frappe._("Table {0} has an unpaid bill ({1}{2}). Open that bill, or pick another table.").format(
            doc.restaurant_table, first.name, f", {waiter_name}" if waiter_name else ""
        )
    )


def first_unpaid_bill(table):
    """The oldest unpaid bill on a table (its own, or one it's merged into):
    whoever took it is the table's waiter."""
    rows = frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 0},
        or_filters={"restaurant_table": table, "custom_merged_tables": ["like", f"%{table}%"]},
        fields=["name", "waiter", "restaurant_table", "custom_merged_tables"],
        order_by="creation asc",
        limit_page_length=0,
    )
    for row in rows:
        merged = [t.strip() for t in (row.custom_merged_tables or "").split(",")]
        # "like %T1%" also matches T10: keep only this table.
        if row.restaurant_table == table or table in merged:
            return row
    return None


def validate_table_reservation_lock(doc, method):
    if not doc.restaurant_table or (doc.order_type or "Dine In") != "Dine In":
        return

    # Check on new document or if table was changed
    if doc.is_new() or doc.has_value_changed("restaurant_table"):
        from ury.ury.api.table_reservation import check_table_reservation, parse_to_datetime
        active_res = check_table_reservation(doc.restaurant_table)
        if active_res and active_res.get("is_lock_window_active") and active_res.get("status") == "Confirmed":
            res_time_raw = active_res.get("reserved_at")
            formatted_res_time = ""
            if res_time_raw:
                try:
                    res_dt = parse_to_datetime(res_time_raw)
                    formatted_res_time = res_dt.strftime("%I:%M %p").lstrip("0")
                except Exception:
                    formatted_res_time = str(res_time_raw)
            frappe.throw(
                frappe._("Table {0} is reserved for {1}. Please choose another table.").format(
                    doc.restaurant_table, formatted_res_time
                )
            )


@contextmanager
def in_merge_sync():
    """Saves made while keeping merged bills in step don't sync again."""
    previous = getattr(frappe.flags, "in_bill_merge_sync", False)
    frappe.flags.in_bill_merge_sync = True
    try:
        yield
    finally:
        frappe.flags.in_bill_merge_sync = previous


def sync_merged_invoice(doc):
    """Keep merged bills in step (see ury.ury.bill_merge).

    While unpaid: the other bills get this bill's printed state and a fresh
    copy of its items and total, so items added after the merge show on the
    combined bill. Payments are not copied: they are set when the merge is
    paid (ury_order.make_invoice pays and submits all its bills together).

    If this bill is submitted some other way (e.g. from the Desk), each other
    bill is paid its own total the same way and submitted too; a failure
    stops this submit rather than leaving one bill paid and the others stuck.
    """
    if getattr(frappe.flags, "in_bill_merge_sync", False):
        return
    if not doc.get("custom_merged_pos_invoice") and not doc.get("custom_merge_group"):
        return

    from ury.ury import bill_merge

    group = [doc.name] + [n for n in bill_merge.members(doc.name) if n != doc.name]
    others = group[1:]
    if not others:
        return

    if doc.docstatus == 1:
        main = max(doc.payments, key=lambda p: flt(p.amount), default=None)
        with in_merge_sync():
            for name in others:
                target = frappe.get_doc("POS Invoice", name)
                target.invoice_printed = doc.invoice_printed
                target.calculate_taxes_and_totals()
                due = flt(target.rounded_total) or flt(target.grand_total)
                if flt(target.paid_amount) + 0.005 < due:
                    target.set("payments", [])
                    if main:
                        target.append("payments", {"mode_of_payment": main.mode_of_payment, "amount": due})
                target.flags.ignore_permissions = True
                target.save()
                target.submit()
        return

    for name in others:
        frappe.db.set_value("POS Invoice", name, "invoice_printed", doc.invoice_printed, update_modified=False)
    bill_merge.refresh(group, only=others)
    for name in others:
        frappe.publish_realtime("pos_invoice_updated", {"name": name, "docstatus": 0})


def on_update(doc, method):
    sync_merged_invoice(doc)


def on_submit(doc, method):
    copies.reset_on_payment(doc)
    sync_merged_invoice(doc)
    release_merged_tables(doc)

def release_merged_tables(doc):

    invoices = [doc]

    if doc.custom_merged_pos_invoice:
        try:
            invoices.append(
                frappe.get_doc(
                    "POS Invoice",
                    doc.custom_merged_pos_invoice
                )
            )
        except Exception:
            pass

    for invoice in invoices:

        # only release dine in tables
        if invoice.order_type != "Dine In":
            continue

        if not invoice.restaurant_table:
            continue

        # Freed once no unpaid bill is left on it (several bills on one table).
        from ury.ury.doctype.ury_order.ury_order import _free_tables_if_no_open_invoices

        _free_tables_if_no_open_invoices(invoice.restaurant_table, invoice.get("custom_merged_tables"))