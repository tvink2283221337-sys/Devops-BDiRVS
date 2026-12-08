import { getUser, loginLink, startPage } from "./common.js?v=appearance-1";

const account = document.querySelector("#home-account");
const accountCard = document.querySelector("#feature-account");
const lendingCard = document.querySelector("#feature-lending");
const lendingLabel = lendingCard.querySelector(".feature-link");

function updateLinks() {
  const user = getUser();
  account.href = user ? "/account" : "/account#login";
  account.textContent = user ? "Мой кабинет" : "Войти в аккаунт";
  accountCard.href = account.href;
  lendingCard.href = user ? "/lending" : loginLink("/lending");
  if (!user) lendingLabel.textContent = "Войти для просмотра →";
  else lendingLabel.textContent = user.role === "reader" ? "Мои книги →" : "Открыть выдачи →";
}

document.addEventListener("library:user", updateLinks);
await startPage();
updateLinks();
