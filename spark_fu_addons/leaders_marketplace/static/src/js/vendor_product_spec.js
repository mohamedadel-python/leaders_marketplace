/* Vendor product form: show only the catalog fields that apply.
 *
 * The category option carries its field set (data-field-set: "equipment" or "part"); the
 * equipment block shows for equipment, the spare-part block for parts, and the used-equipment
 * block only when the condition is used; the choices "for rent", "for sale" and "used"
 * are offered only when the chosen category accepts them; the inspection notice only when the category
 * also asks for an inspection (data-inspection). Without this file every block shows.
 *
 * Also: "Other" in the brand list opens a text box; the model list follows the chosen
 * brand; a used item is one piece and is inspected before it is published; the rent price
 * shows only for a product offered for rent.
 */
(function () {
    "use strict";

    function toggle(el, visible) {
        if (el) {
            el.classList.toggle("d-none", !visible);
        }
    }

    // the machine's model list: only the chosen brand's models (and those without a brand yet), narrowed by the
    // search box; a model of another brand is unticked so it is not sent
    function filterModels(form) {
        var brand = form.querySelector("#lm_sp_brand");
        var chosen = brand && brand.value && brand.value !== "__other__" ? brand.value : "";
        var search = form.querySelector("#lm_sp_model_search");
        var needle = search ? search.value.trim().toLowerCase() : "";
        form.querySelectorAll("[data-lm-eqmodel]").forEach(function (row) {
            var of = row.getAttribute("data-brand");
            var ofBrand = !chosen || !of || of === chosen;
            var box = row.querySelector("input");
            if (!ofBrand && box) {
                box.checked = false;
            }
            var found = !needle || (row.textContent || "").toLowerCase().indexOf(needle) !== -1;
            row.classList.toggle("d-none", !ofBrand || !found);
        });
    }

    // Offer only the options of ``select`` that ``allowed`` ({value: bool}) accepts; when the chosen one is no
    // longer offered, move to ``fallback`` (or the first option that is).
    function restrict(select, allowed, fallback) {
        if (!select) {
            return;
        }
        Array.prototype.forEach.call(select.options, function (option) {
            if (!option.value) {
                return; // the "Choose ..." text stays a text: never offered in the list
            }
            var ok = allowed[option.value] !== false;
            option.hidden = !ok;
            option.disabled = !ok;
        });
        var current = select.options[select.selectedIndex];
        if (current && current.disabled && current.value) { // nothing chosen yet stays unchosen
            var target = fallback && Array.prototype.some.call(select.options, function (o) {
                return o.value === fallback && !o.disabled;
            }) ? fallback : null;
            if (target === null) {
                var first = Array.prototype.find.call(select.options, function (o) { return !o.disabled && o.value; });
                target = first ? first.value : "";
            }
            select.value = target;
        }
    }

    function update(form) {
        var category = form.querySelector("#lm_pf_categ");
        var condition = form.querySelector("#lm_sp_condition");
        var option = category && category.options[category.selectedIndex];
        var fieldSet = option ? option.getAttribute("data-field-set") || "" : "";
        // what the chosen category allows: only the choices it accepts are offered (the same rules the
        // review applies later: rent, buy, used). No category chosen yet: everything is offered.
        var allows = function (name) { return !option || option.getAttribute(name) !== "0"; };
        restrict(form.querySelector("#lm_sp_listing"), {rent: allows("data-can-rent"), sale: allows("data-can-buy")}, null);
        restrict(condition, {used: allows("data-accepts-used")}, "new");
        var used = condition && condition.value === "used";
        form.querySelectorAll("[data-lm-spec]").forEach(function (block) {
            var kind = block.getAttribute("data-lm-spec");
            var visible = kind === "used" ? used : kind === fieldSet;
            block.classList.toggle("d-none", !visible);
        });
        // the notice only shows when the chosen category asks for an inspection before publishing
        var inspected = option && option.getAttribute("data-inspection") === "1";
        toggle(form.querySelector("#lm_used_notice"), used && inspected);

        var brand = form.querySelector("#lm_sp_brand");
        toggle(form.querySelector("#lm_sp_brand_other"), brand && brand.value === "__other__");

        var listing = form.querySelector("#lm_sp_listing");
        toggle(form.querySelector("#lm_sp_rent_wrap"), listing && listing.value === "rent");
        // setting "one price for rental products": a rent-only product has no sale price on the form
        var priceCol = form.querySelector("#lm_pf_price_col");
        if (priceCol && priceCol.getAttribute("data-rent-single") === "1") {
            var rentOnly = !!listing && listing.value === "rent";
            toggle(priceCol, !rentOnly);
            var priceInput = priceCol.querySelector("input[name='price']");
            if (priceInput) {
                priceInput.disabled = rentOnly;
            }
        }

        // a used item is one piece
        var qty = form.querySelector("#lm_pf_qty");
        if (qty) {
            if (used) {
                qty.value = "1";
            }
            qty.readOnly = !!used;
            toggle(form.querySelector("#lm_pf_qty_used"), used);
        }
    }

    function init() {
        var form = document.getElementById("lm_product_form");
        if (!form || !form.querySelector("#lm_spec_card")) {
            return;
        }
        form.addEventListener("change", function (event) {
            var id = event.target && event.target.id;
            if (id === "lm_sp_brand") {
                filterModels(form);
            }
            if (["lm_pf_categ", "lm_sp_condition", "lm_sp_brand", "lm_sp_listing"].indexOf(id) !== -1) {
                update(form);
            }
        });
        filterModels(form);
        update(form);
        var modelSearch = form.querySelector("#lm_sp_model_search");
        if (modelSearch) {
            modelSearch.addEventListener("input", function () { filterModels(form); });
        }
        // the spare part's model list: the search box only hides rows (ticked ones are still sent)
        var search = form.querySelector("#lm_sp_compat_search");
        if (search) {
            search.addEventListener("input", function () {
                var needle = search.value.trim().toLowerCase();
                form.querySelectorAll("[data-lm-compat]").forEach(function (row) {
                    var text = (row.textContent || "").toLowerCase();
                    row.classList.toggle("d-none", !!needle && text.indexOf(needle) === -1);
                });
            });
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
