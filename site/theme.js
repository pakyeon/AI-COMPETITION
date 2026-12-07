(() => {
  const storageKey = "competition-calendar-theme";
  const system = matchMedia("(prefers-color-scheme: dark)");
  let choice;
  try {
    choice = localStorage.getItem(storageKey);
  } catch {
    // The theme still works when browser storage is blocked.
  }
  const root = document.documentElement;
  const meta = document.querySelector('meta[name="theme-color"]');
  let toggle;

  function apply(theme) {
    const dark = theme === "dark";
    root.dataset.theme = theme;
    meta.content = dark ? "#000000" : "#f5f5f7";
    if (toggle) {
      toggle.setAttribute("aria-pressed", String(dark));
      toggle.title = dark ? "화이트 모드로 전환" : "다크 모드로 전환";
    }
  }

  const currentTheme = () => choice === "light" || choice === "dark" ? choice : system.matches ? "dark" : "light";
  apply(currentTheme());
  system.addEventListener("change", () => apply(currentTheme()));
  document.addEventListener("DOMContentLoaded", () => {
    toggle = document.getElementById("theme-toggle");
    apply(currentTheme());
    toggle.addEventListener("click", () => {
      choice = root.dataset.theme === "dark" ? "light" : "dark";
      try {
        localStorage.setItem(storageKey, choice);
      } catch {
        // Retain the selected theme for this page.
      }
      apply(choice);
    });
  });
})();
