import { api, getUser, startPage } from "../assets/common.js";
import { startCatalog } from "./catalog.js?v=showcase-1";

await startPage();
await startCatalog({ api, getUser });
