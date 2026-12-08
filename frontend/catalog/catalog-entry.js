import { api, getUser, startPage } from "../assets/common.js?v=appearance-2";
import { startCatalog } from "./catalog.js?v=theme-1";

await startPage();
await startCatalog({ api, getUser });
