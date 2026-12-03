import frappe
from frappe import _

import base64
import os

from pypdf import PdfWriter
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from ury.ury.doctype.ury_order.ury_order import release_merge_cluster_tables

no_cache = 1

base_template_path = "www/printview.html"
standard_format = "templates/print_formats/standard.html"

from frappe.www.printview import validate_print_permission

from ury.ury import roles as ury_roles
from ury.ury.printing import copies


@frappe.whitelist()
def network_printing(
    doctype,
    name,
    printer_setting,
    print_format=None,
    doc=None,
    no_letterhead=0,
):
    validate_print_permission(frappe.get_doc(doctype, name))
    ury_roles.require_bill_printing(doctype, name)
    return _network_print(doctype, name, printer_setting, print_format, doc, no_letterhead)


def _network_print(doctype, name, printer_setting, print_format=None, doc=None, no_letterhead=0, copy=None):
    """`copy`: print COPY on top (a reprint). Worked out here unless the caller
    already did, for one print going to several printers."""
    from ury.ury.printing import queue

    if copy is None:
        copy = doctype == "POS Invoice" and copies.is_copy(name)

    # Marking a bill printed (below) keeps the order's `modified`: printing is
    # not an edit, and the POS refuses the next change to an order whose
    # `modified` moved ("This order has been modified").
    if queue.agent_for_printer(printer_setting):
        # A PC at the restaurant prints it; the POS gets an alert if it fails.
        queue.send(
            doctype,
            name,
            printer_setting,
            print_format,
            branch=frappe.db.get_value(doctype, name, "branch") if doctype == "POS Invoice" else None,
            label=_("Bill · {0}").format(
                frappe.db.get_value(doctype, name, "restaurant_table") or name
                if doctype == "POS Invoice"
                else name
            ),
            copy=copy,
        )
        if doctype == "POS Invoice":
            restaurant_table, invoice_printed = frappe.db.get_value(
                "POS Invoice", name, ["restaurant_table", "invoice_printed"]
            )
            frappe.db.set_value("POS Invoice", name, "invoice_printed", 1, update_modified=False)
            # The table stays occupied until the bill is paid (see ury_order.make_invoice).
        return "Success"

    try:
        print_settings = frappe.get_doc("Network Printer Settings", printer_setting)

        try:
            import cups
        except ImportError:
            return "Failed to import cups"

        try:
            cups.setServer(print_settings.server_ip)
            cups.setPort(print_settings.port)
            conn = cups.Connection()
        except Exception as e:
            return f"Failed to connect to the printer: {str(e)}"

        try:
            if copy:
                from frappe.utils.pdf import get_pdf

                html = frappe.get_print(doctype, name, print_format, doc=doc, no_letterhead=no_letterhead)
                output = get_pdf(copies.mark(html))
            else:
                output = PdfWriter()
                output = frappe.get_print(
                    doctype,
                    name,
                    print_format,
                    doc=doc,
                    no_letterhead=no_letterhead,
                    as_pdf=True,
                    output=output,
                )
            file_path = os.path.join(
                "/", "tmp", f"frappe-pdf-{frappe.generate_hash()}.pdf"
            )
            try:
                with open(file_path, "wb") as f:
                    if isinstance(output, bytes):
                        f.write(output)
                    else:
                        output.write(f)
                conn.printFile(print_settings.printer_name, file_path, name, {})

                restaurant_table, invoice_printed, name = frappe.db.get_value(
                    "POS Invoice", name, ["restaurant_table", "invoice_printed", "name"]
                )

                frappe.db.set_value("POS Invoice", name, "invoice_printed", 1, update_modified=False)
                # The table stays occupied until the bill is paid (see ury_order.make_invoice).

                return "Success"
            finally:
                if os.path.exists(file_path):
                    os.remove(file_path)
        except Exception as e:
            return f"Failed to print: {str(e)}"
    except Exception as e:
        import traceback

        traceback.print_exc()  # Print the full traceback for debugging
        return f"An error occurred: {str(e)}"


@frappe.whitelist()
def select_network_printer(pos_profile, invoice_id):
    invoice_doc = frappe.get_doc("POS Invoice", invoice_id)
    if not frappe.has_permission("POS Invoice", "write", doc=invoice_doc):
        frappe.throw(_("Not permitted to print this invoice"), frappe.PermissionError)
    ury_roles.require_bill_printing("POS Invoice", invoice_id)

    table = frappe.db.get_value("POS Invoice", invoice_id, "restaurant_table")
    print_format = frappe.db.get_value("POS Profile", pos_profile, "print_format")

    # A waiter signed in at a station with its own bill printer prints there.
    from ury.ury.station.session import station_bill_printer

    # One print, even on several printers: all copies or none.
    copy = copies.is_copy(invoice_id)

    station_printer = station_bill_printer()
    if station_printer:
        return _network_print("POS Invoice", invoice_id, station_printer, print_format, copy=copy)

    if table:
        room = frappe.db.get_value("URY Table", table, "restaurant_room")
        room_bill_printers = frappe.get_all(
            "URY Printer Settings",
            filters={"parent": room, "parenttype": "URY Room", "bill": 1},
            pluck="printer",
            order_by="idx"
        )
        if room_bill_printers:
            for printer in room_bill_printers:
                print = _network_print(
                    "POS Invoice", invoice_id, printer, print_format, copy=copy
                )
            return print

    else:
        pos_bill_printers = frappe.get_all(
            "URY Printer Settings",
            filters={"parent": pos_profile, "parenttype": "POS Profile", "bill": 1},
            pluck="printer",
            order_by="idx"
        )
        if pos_bill_printers:
            for printer in pos_bill_printers:
                print = _network_print(
                    "POS Invoice", invoice_id, printer, print_format, copy=copy
                )
            return print


@frappe.whitelist()
def qz_print_update(invoice):
    ury_roles.require_bill_printing("POS Invoice", invoice)
    try:
        invoice_doc = frappe.get_doc("POS Invoice", invoice)
        if not frappe.has_permission("POS Invoice", "write", doc=invoice_doc):
            frappe.throw(_("Not permitted to print this invoice"), frappe.PermissionError)

        table = frappe.db.get_value("POS Invoice", invoice, "restaurant_table")
        
        if table == None or table == "":
            # Update invoice_printed
            frappe.db.set_value(
                "POS Invoice", invoice, "invoice_printed", 1, update_modified=False
            )
            
            # Validate the update
            new_invoice_printed = frappe.db.get_value("POS Invoice", invoice, "invoice_printed")
            if new_invoice_printed != 1:
                return {"status": "Failure"}                
        else:
            invoice_printed = frappe.db.get_value("POS Invoice", invoice, "invoice_printed")

            if invoice_printed == 0:
                # Update invoice_printed
                frappe.db.set_value(
                    "POS Invoice", invoice, "invoice_printed", 1, update_modified=False
                )

                # The table stays occupied until the bill is paid (see ury_order.make_invoice).
                new_invoice_printed = frappe.db.get_value("POS Invoice", invoice, "invoice_printed")
                if new_invoice_printed != 1:
                    return {"status": "Failure"}
        
        # Merged bills print as one bill: the others are printed too.
        from ury.ury import bill_merge

        for partner in bill_merge.members(invoice)[1:]:
            frappe.db.set_value("POS Invoice", partner, "invoice_printed", 1, update_modified=False)

        # Every way of printing ends here, once per print: the next one is a copy.
        copies.count_print(invoice)

        return {"status": "Success"}
        
    except Exception as e:
        frappe.log_error(message=e, title="Print Fail")
        frappe.throw(_("Error while printing order",e))                   
        return {"status": "Failure"}


@frappe.whitelist()
def print_pos_page(doctype, name, print_format):
    doc_to_check = frappe.get_doc(doctype, name)
    if not frappe.has_permission(doctype, "write", doc=doc_to_check):
        frappe.throw(_("Not permitted to print this document"), frappe.PermissionError)

    data = {"name": name, "doctype": doctype, "print_format": print_format}

    restaurant_table, branch, name = frappe.db.get_value(
        "POS Invoice", name, ["restaurant_table", "branch", "name"]
    )
    print_channel = "{}_{}".format("print", branch)
    frappe.publish_realtime(print_channel, {"data": data})

    invoice_printed = frappe.db.get_value("POS Invoice", name, "invoice_printed")

    if invoice_printed == 0:
        frappe.db.set_value("POS Invoice", name, "invoice_printed", 1, update_modified=False)
        # The table stays occupied until the bill is paid (see ury_order.make_invoice).


@frappe.whitelist()
def qz_certificate():
    site_config = frappe.get_site_config()
    qz_key_value = site_config.get("qz_cert")

    return qz_key_value


# Roles allowed to request QZ Tray signatures. The private key never leaves
# the server; these users may only ask the server to sign a payload.
QZ_SIGNING_ROLES = {
    "Administrator",
    "System Manager",
    "URY Admin",
    "URY Manager",
    "URY Cashier",
}


def _get_qz_private_key():
    """Read the QZ private key server-side.

    `qz_private_key` in site_config may hold the PEM contents directly or a
    path relative to the site's `private` folder.
    """
    key_value = (frappe.get_site_config().get("qz_private_key") or "").strip()

    if not key_value:
        frappe.throw(_("QZ private key is not configured in site config"))

    if key_value.startswith("-----BEGIN"):
        return key_value.encode()

    private_root = os.path.abspath(frappe.get_site_path("private"))
    key_path = os.path.abspath(frappe.get_site_path("private", key_value))

    if os.path.commonpath([key_path, private_root]) != private_root:
        frappe.throw(_("Invalid QZ private key path in site config"))

    with open(key_path, "rb") as key_file:
        return key_file.read()


@frappe.whitelist()
def signature_promise(toSign=None):
    """Server-side QZ Tray signing endpoint (sign-only)."""
    if frappe.session.user == "Guest":
        frappe.throw(_("Not permitted"), frappe.PermissionError)

    if not QZ_SIGNING_ROLES.intersection(frappe.get_roles()):
        frappe.throw(_("Not permitted"), frappe.PermissionError)

    if not toSign:
        frappe.throw(_("Missing payload to sign"))

    private_key = serialization.load_pem_private_key(
        _get_qz_private_key(), password=None
    )

    signature = private_key.sign(
        toSign.encode("utf-8"),
        padding.PKCS1v15(),
        hashes.SHA512(),
    )

    return base64.b64encode(signature).decode("ascii")
