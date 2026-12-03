// Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('URY Report Settings', {
	refresh: function(frm) {
        frm.page.wrapper.find(".comment-box").css({'display':'none'});
		frm.set_query("buying_price_list", function() {
            return {
                "filters": {
                    "buying":1
                }
            }
        });
        if (!frm.doc.__islocal && frm.doc.daily_report_enabled) {
            const pick_day = (title, action) => frappe.prompt(
                [{ fieldname: 'day', fieldtype: 'Date', label: __('Day'), reqd: 1, default: frappe.datetime.add_days(frappe.datetime.get_today(), -1) }],
                (values) => action(values.day), title
            );
            frm.add_custom_button(__('Send Day Report Now'), () => pick_day(__('Send the day report'), (day) => {
                frappe.call({
                    method: 'ury.ury.daily_report.send_now',
                    args: { settings: frm.doc.name, day },
                    freeze: true,
                    callback: (r) => frappe.show_alert({ message: __('Sent to {0}', [(r.message || []).join(', ')]), indicator: 'green' }),
                });
            }), __('Day Report'));
            frm.add_custom_button(__('Download Day Report'), () => pick_day(__('Download the day report'), (day) => {
                window.open(`/api/method/ury.ury.daily_report.download?settings=${encodeURIComponent(frm.doc.name)}&day=${day}`);
            }), __('Day Report'));
        }
        if(frm.doc.__islocal){
            frm.clear_table('consumables');
            frm.add_child('consumables', {
                material:"Gas",
                cost_per_unit: 0.0
            });
            frm.add_child('consumables', {
                material:"Charcoal",
                cost_per_unit: 0.0
            });
            frm.refresh_field('consumables');
        }
	}
});
