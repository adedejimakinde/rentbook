// Ask before a risky form is sent: any form with data-confirm opens a dialog first.
// data-confirm is the question; data-confirm-yes labels the button that goes ahead.
(function () {
  function ask(form, submitter) {
    var dialog = document.createElement("dialog");
    dialog.className = "app-dialog";
    dialog.setAttribute("aria-labelledby", "confirm-title");
    var title = document.createElement("h2");
    title.id = "confirm-title";
    title.className = "t-h3";
    title.textContent = form.dataset.confirm;
    var note = document.createElement("p");
    note.className = "app-sub mt-1";
    note.textContent = form.dataset.confirmNote || "This cannot be undone.";
    var row = document.createElement("div");
    row.className = "mt-5 flex flex-wrap justify-end gap-2";
    var no = document.createElement("button");
    no.type = "button";
    no.className = "btn btn-quiet btn-sm";
    no.textContent = "Go back";
    var yes = document.createElement("button");
    yes.type = "button";
    yes.className = "btn btn-danger btn-sm";
    yes.textContent = form.dataset.confirmYes || "Yes, go ahead";
    row.append(no, yes);
    dialog.append(title, note, row);
    document.body.append(dialog);
    no.addEventListener("click", function () { dialog.close(); });
    dialog.addEventListener("close", function () { dialog.remove(); });
    yes.addEventListener("click", function () {
      form.dataset.confirmed = "1";
      dialog.close();
      if (form.requestSubmit) { form.requestSubmit(submitter || undefined); } else { form.submit(); }
    });
    dialog.showModal();
    no.focus();
  }
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.dataset || !form.dataset.confirm) { return; }
    if (form.dataset.confirmed === "1") { delete form.dataset.confirmed; return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    ask(form, event.submitter);
  }, true);
})();
