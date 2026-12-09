/* Run forms (the full "log a workout" form and the Dashboard's quick log).
   Choosing "Strength" hides the fields that do not apply to a gym session
   (distance, temperature, pace) and calls Time "Duration". The page is drawn
   in the right state by the server first; this only keeps it right when you
   change the Type. The server checks everything again when you save. */
(function () {
  function bind(root) {
    var select = root.querySelector('select[name="type"]');
    if (!select) return;
    var hint = document.querySelector("[data-run-form-hint]");
    function apply() {
      var kind = select.value;
      root.setAttribute("data-kind", kind);
      if (hint) hint.setAttribute("data-kind", kind);
      if (kind === "strength") {
        // do not send a leftover distance or temperature with a gym session
        root.querySelectorAll(".hide-strength input").forEach(function (box) { box.value = ""; });
      }
    }
    select.addEventListener("change", apply);
    apply();
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-run-form]"), bind);
})();
