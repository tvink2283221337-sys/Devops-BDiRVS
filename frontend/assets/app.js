import { getUser, logout, restoreSession } from "./common.js";

const page = document.body.dataset.page || "home";

  const $ = (id) => document.getElementById(id);
  const node = (tag, cls = "", value = null) => {
    const result = document.createElement(tag);
    if (cls) result.className = cls;
    if (value !== null) result.textContent = String(value);
    return result;
  };
  const append = (parent, ...children) => {
    for (const child of children) if (child !== null && child !== undefined) parent.append(child);
    return parent;
  };
  function navLink(text, href, selected) {
    const link = node("a", selected ? "nav-link selected" : "nav-link", text);
    link.href = href;
    if (selected) link.setAttribute("aria-current", "page");
    return link;
  }

  function renderHeader() {
    const header = $("site-header");
    if (!header) return;
    header.replaceChildren();
    const wrap = node("div", "container header-inner");
    const brand = node("a", "brand");
    brand.href = "/";
    append(brand, node("span", "brand-mark", "L"), node("span", "brand-name", "LIBRARY HUB"));
    const nav = node("nav", "main-nav");
    nav.setAttribute("aria-label", "Основная навигация");
    append(nav,
      navLink("Главная", "/", page === "home"),
      navLink("Каталог", "/catalog/index.html", page === "catalog"),
      navLink("Выдача", "/lending/index.html", page === "lending")
    );
    const actions = node("div", "account-actions");
    const user = getUser();
    if (user) {
      const profile = navLink(user.username, "/users/index.html", page === "users");
      profile.classList.add("profile-link");
      const leave = node("button", "btn mini ghost", "Выйти");
      leave.type = "button";
      leave.addEventListener("click", async () => {
        leave.disabled = true;
        try { await logout(); }
        catch (error) { showError(error); }
        finally { leave.disabled = false; }
      });
      append(actions, profile, leave);
    } else {
      const login = navLink("Войти", "/users/index.html", page === "users");
      login.classList.add("login-link");
      actions.append(login);
    }
    append(wrap, brand, nav, actions);
    header.append(wrap);
  }

  function renderFooter() {
    const footer = $("site-footer");
    if (!footer) return;
    const contents = node("div", "container footer-inner");
    append(contents, node("span", "footer-brand", "LIBRARY HUB"),
      node("span", "muted tiny", "Users · Catalog · Lending · RabbitMQ"));
    footer.append(contents);
  }

function showError(error) {
  const region = $("toast-region");
  region?.replaceChildren(node("div", "toast error", error.message));
}

document.addEventListener("library:user", renderHeader);
renderHeader();
renderFooter();
restoreSession().catch(showError);
