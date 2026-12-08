import { api, getUser, startPage } from "../assets/common.js";
import { startCatalog } from "./catalog.js";

await startPage();
await startCatalog({ api, getUser });
