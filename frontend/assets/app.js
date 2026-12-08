import { getUser, startPage } from "./common.js";

const account = document.querySelector("#home-account");
function updateAccount() {
  account.href = getUser() ? "/account" : "/account#login";
  account.textContent = getUser() ? "Мой кабинет" : "Войти";
}
document.addEventListener("library:user", updateAccount);
await startPage();
updateAccount();
