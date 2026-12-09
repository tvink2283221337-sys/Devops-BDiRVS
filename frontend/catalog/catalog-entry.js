import { api, getUser, startPage } from "../assets/common.js?v=header-1";
import { startCatalog } from "./catalog.js?v=header-1";

await startPage();
await startCatalog({ api, getUser });
