// A complimentary bill (ury.ury.complimentary) is closed without a sale, so
// ERPNext keeps it cancelled; label it "Complimentary" in the POS Invoice list
// and on its form instead of "Cancelled".
(() => {
	const settings = (frappe.listview_settings["POS Invoice"] =
		frappe.listview_settings["POS Invoice"] || {});
	settings.add_fields = [...(settings.add_fields || []), "custom_complimentary"];
	settings.has_indicator_for_cancelled = true;
	const standard = settings.get_indicator;
	settings.get_indicator = function (doc) {
		if (doc.docstatus == 2) {
			return cint(doc.custom_complimentary)
				? [__("Complimentary"), "purple", "custom_complimentary,=,1"]
				: [__("Cancelled"), "red", "docstatus,=,2"];
		}
		return standard ? standard(doc) : undefined;
	};
})();
