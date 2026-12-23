import "server-only";

import type { AuthSettings } from "./access";
import { readAuthSettings } from "./access";

export function authSettings(): AuthSettings {
  return readAuthSettings(process.env, process.env.NODE_ENV);
}
