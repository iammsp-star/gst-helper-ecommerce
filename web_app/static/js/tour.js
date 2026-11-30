/* tour.js — guided tour keyboard navigation */

document.addEventListener("DOMContentLoaded", () => {
  const steps = document.querySelectorAll(".tour .step");
  const num = steps.length;
  let current = 0;

  function show(index) {
    steps.forEach((s, i) => {
      s.classList.toggle("step-current", i === index);
    });
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight" || e.key === " ") {
      e.preventDefault();
      current = Math.min(current + 1, num - 1);
      show(current);
    } else if (e.key === "ArrowLeft") {
      current = Math.max(current - 1, 0);
      show(current);
    } else if (e.key === "Home") {
      current = 0;
      show(current);
    } else if (e.key === "End") {
      current = num - 1;
      show(current);
    }
  });

  show(current);
});
