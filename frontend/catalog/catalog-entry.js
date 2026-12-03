import { api, getUser } from "../assets/common.js";
import { startCatalog } from "./catalog.js";

await startCatalog({ api, getUser });
