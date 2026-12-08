// Set preferences before the stylesheet is rendered.
(() => {
  const key = "library-hub-appearance";
  const legacyKey = "library-hub-theme";
  const defaults = Object.freeze({ theme: "dark", size: "normal", motion: "system" });
  const system = window.matchMedia("(prefers-color-scheme: light)");
  const choose = (value, allowed, fallback) => allowed.includes(value) ? value : fallback;
  function normalize(value) {
    return {
      theme: choose(value?.theme, ["dark", "light", "system"], defaults.theme),
      size: choose(value?.size, ["normal", "large", "xlarge"], defaults.size),
      motion: choose(value?.motion, ["system", "off"], defaults.motion),
    };
  }
  function read() {
    try {
      const record = localStorage.getItem(key);
      return record === null ? normalize({ theme: localStorage.getItem(legacyKey) }) : normalize(JSON.parse(record));
    } catch { return normalize(defaults); }
  }
  let current = read();
  function render() {
    const light = current.theme === "light" || (current.theme === "system" && system.matches);
    Object.assign(document.documentElement.dataset, {
      theme: light ? "light" : "dark", font: current.size, motion: current.motion,
    });
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", light ? "#f8f4ec" : "#0d1624");
    window.dispatchEvent(new Event("library:appearance"));
  }
  window.LibraryAppearance = Object.freeze({
    read: () => ({ ...current }),
    write(patch) {
      current = normalize({ ...current, ...patch });
      let saved = true;
      try { localStorage.setItem(key, JSON.stringify(current)); }
      catch { saved = false; }
      render();
      return saved;
    },
    reset() { return this.write(defaults); },
  });
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === legacyKey || event.key === null) {
      current = read();
      render();
    }
  });
  system.addEventListener("change", () => { if (current.theme === "system") render(); });
  render();
})();
