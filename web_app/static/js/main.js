/* main.js — small behaviours for the results dashboard */

document.addEventListener("DOMContentLoaded", () => {
  const btn = document.getElementById("btn-copy-json");
  if (btn) {
    btn.addEventListener("click", async () => {
      const pre = document.getElementById("json-preview");
      if (!pre) return;
      try {
        await navigator.clipboard.writeText(pre.textContent);
        btn.textContent = "Copied!";
        setTimeout(() => { btn.textContent = "Copy JSON"; }, 1500);
      } catch (err) {
        console.error(err);
      }
    });
  }

  document.querySelectorAll(".toggle-detail").forEach((t) => {
    t.addEventListener("click", () => {
      const target = document.getElementById(t.dataset.target);
      if (target) target.hidden = !target.hidden;
    });
  });
});
