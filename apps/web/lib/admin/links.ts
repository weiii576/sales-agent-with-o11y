export type LinkHosts = ReadonlySet<string>;

type Environment = Readonly<Record<string, string | undefined>>;

const GITHUB_HOST = "github.com";
const DEFAULT_LANGSMITH_ENDPOINT = "https://aws.api.smith.langchain.com";

export function langsmithSiteHost(endpoint: string): string | null {
  if (!URL.canParse(endpoint)) return null;
  const url = new URL(endpoint);
  if (url.protocol !== "https:") return null;
  return url.hostname
    .split(".")
    .filter((label) => label !== "api")
    .join(".");
}

export function readLinkHosts(env: Environment): LinkHosts {
  const langsmith = langsmithSiteHost(
    env.LANGSMITH_ENDPOINT?.trim() || DEFAULT_LANGSMITH_ENDPOINT,
  );
  return new Set(langsmith === null ? [GITHUB_HOST] : [GITHUB_HOST, langsmith]);
}

export function allowedHref(value: string, hosts: LinkHosts): string | null {
  if (!URL.canParse(value)) return null;
  const url = new URL(value);
  const plainHttps =
    url.protocol === "https:" && url.port === "" && url.username === "" && url.password === "";
  return plainHttps && hosts.has(url.hostname) ? url.href : null;
}
