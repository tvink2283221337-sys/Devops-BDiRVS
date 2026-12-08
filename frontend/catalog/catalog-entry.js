import { api, getUser, startPage } from "../assets/common.js?v=discover-1";
import { startCatalog } from "./catalog.js?v=discover-1";

await startPage();
await startCatalog({ api, getUser });
