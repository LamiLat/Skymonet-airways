"use strict";

document.addEventListener("DOMContentLoaded", () => {
  initSeatMap();
  initCancelConfirmations();
});

function initSeatMap() {
  const map = document.getElementById("seat-map");
  const hiddenInput = document.getElementById("selected_seats");
  const counterEl = document.getElementById("seat-counter");
  const listEl = document.getElementById("selected-seat-list");
  const totalEl = document.getElementById("live-total-fare");
  const continueBtn = document.getElementById("seat-continue-btn");

  if (!map || !hiddenInput || !counterEl || !listEl || !totalEl || !continueBtn) {
    return;
  }

  const requiredCount = Number(map.dataset.requiredSeats || "1");
  const buttons = Array.from(map.querySelectorAll(".seat-btn:not(:disabled)"));

  let selected = hiddenInput.value
    ? hiddenInput.value.split(",").map((s) => s.trim()).filter(Boolean)
    : [];

  const seatMeta = new Map();
  buttons.forEach((btn) => {
    seatMeta.set(btn.dataset.seat, {
      button: btn,
      cabin: btn.dataset.cabin || "Economy",
      fare: Number(btn.dataset.fare || "0"),
    });
  });

  // Drop any preselected seat that is no longer available
  selected = selected.filter((code) => seatMeta.has(code)).slice(0, requiredCount);

  function render() {
    buttons.forEach((btn) => {
      const code = btn.dataset.seat;
      btn.classList.toggle("seat-selected", selected.includes(code));
    });

    hiddenInput.value = selected.join(",");
    counterEl.textContent = `${selected.length} / ${requiredCount}`;

    while (listEl.firstChild) {
      listEl.removeChild(listEl.firstChild);
    }

    let totalFare = 0;
    if (selected.length === 0) {
      const hint = document.createElement("span");
      hint.className = "muted-hint";
      hint.textContent = "Click seats on the cabin map to assign passengers.";
      listEl.appendChild(hint);
    } else {
      selected.forEach((code) => {
        const info = seatMeta.get(code);
        if (!info) return;
        totalFare += info.fare;

        const chip = document.createElement("span");
        chip.className = "seat-chip";
        chip.textContent = `${code} (${info.cabin} $${info.fare})`;
        listEl.appendChild(chip);
      });
    }

    totalEl.textContent = `$${totalFare}`;
    continueBtn.disabled = selected.length !== requiredCount;
  }

  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const code = btn.dataset.seat;
      const existingIdx = selected.indexOf(code);
      if (existingIdx !== -1) {
        selected.splice(existingIdx, 1);
      } else if (selected.length < requiredCount) {
        selected.push(code);
      } else {
        // Replace the oldest selected seat when at capacity
        selected.shift();
        selected.push(code);
      }
      render();
    });
  });

  render();
}

function initCancelConfirmations() {
  const forms = document.querySelectorAll(".confirm-cancel-form");
  forms.forEach((form) => {
    form.addEventListener("submit", (event) => {
      const ok = window.confirm(
        "Cancel this booking and release all assigned seats?"
      );
      if (!ok) {
        event.preventDefault();
      }
    });
  });
}
