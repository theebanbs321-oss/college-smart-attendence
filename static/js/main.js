/**
 * main.js — Lightweight progressive enhancements for Smart Attendance.
 * No external dependencies required.
 */

document.addEventListener("DOMContentLoaded", () => {
  // 1. Mobile sidebar drawer toggle
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const menuBtn = document.getElementById("menuToggle");

  const closeSidebar = () => {
    if (sidebar) sidebar.classList.remove("open");
    if (backdrop) backdrop.classList.remove("open");
  };

  if (menuBtn && sidebar && backdrop) {
    menuBtn.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      backdrop.classList.toggle("open");
    });
    backdrop.addEventListener("click", closeSidebar);
  }

  // 2. Dismissible flash alerts
  document.querySelectorAll(".alert-close").forEach((btn) => {
    btn.addEventListener("click", () => {
      const alert = btn.closest(".alert");
      if (alert) alert.remove();
    });
  });

  // 3. Mark Attendance: bulk buttons & live status counts
  const markForm = document.getElementById("markAttendanceForm");
  if (markForm) {
    const updateCounts = () => {
      const present = markForm.querySelectorAll('input[type="radio"][value="Present"]:checked').length;
      const late = markForm.querySelectorAll('input[type="radio"][value="Late"]:checked').length;
      const absent = markForm.querySelectorAll('input[type="radio"][value="Absent"]:checked').length;

      const pEl = document.getElementById("livePresent");
      const lEl = document.getElementById("liveLate");
      const aEl = document.getElementById("liveAbsent");
      if (pEl) pEl.textContent = present;
      if (lEl) lEl.textContent = late;
      if (aEl) aEl.textContent = absent;
    };

    markForm.addEventListener("change", updateCounts);

    document.querySelectorAll("[data-mark-all]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-mark-all");
        markForm
          .querySelectorAll(`input[type="radio"][value="${target}"]`)
          .forEach((radio) => {
            radio.checked = true;
          });
        updateCounts();
      });
    });

    updateCounts();
  }

  // 4. Copy Smart Check-In code button
  document.querySelectorAll("[data-copy-code]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const code = btn.getAttribute("data-copy-code");
      const original = btn.textContent;
      try {
        await navigator.clipboard.writeText(code);
        btn.textContent = "Copied!";
      } catch {
        btn.textContent = code;
      }
      setTimeout(() => {
        btn.textContent = original;
      }, 1500);
    });
  });

  // 5. Instant client-side filter for tables with [data-table-filter]
  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    const targetSelector = input.getAttribute("data-table-filter");
    const table = document.querySelector(targetSelector);
    if (!table) return;

    input.addEventListener("input", () => {
      const q = input.value.trim().toLowerCase();
      table.querySelectorAll("tbody tr").forEach((row) => {
        const match = row.textContent.toLowerCase().includes(q);
        row.style.display = match ? "" : "none";
      });
    });
  });
});
