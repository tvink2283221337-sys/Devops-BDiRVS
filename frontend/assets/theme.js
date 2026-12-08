// Apply a saved preference before the stylesheet is rendered.
(() => {
  try {
    if (localStorage.getItem("library-hub-theme") === "light") {
      document.documentElement.dataset.theme = "light";
      document.querySelector('meta[name="theme-color"]')?.setAttribute("content", "#f8f4ec");
    }
  } catch {
    // Storage can be disabled; the default dark theme still works.
  }
})();
