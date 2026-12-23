import { describe, expect, it } from "vitest";

import { allowedHref, langsmithSiteHost, readLinkHosts } from "./links";

describe("the hosts the console links to", () => {
  it("derives the LangSmith site from the API endpoint of the same region", () => {
    expect(langsmithSiteHost("https://aws.api.smith.langchain.com")).toBe(
      "aws.smith.langchain.com",
    );
    expect(langsmithSiteHost("https://api.smith.langchain.com")).toBe("smith.langchain.com");
    expect(langsmithSiteHost("https://eu.api.smith.langchain.com/")).toBe(
      "eu.smith.langchain.com",
    );
  });

  it("has no LangSmith host for an endpoint that is not an https URL", () => {
    expect(langsmithSiteHost("http://aws.api.smith.langchain.com")).toBeNull();
    expect(langsmithSiteHost("not a url")).toBeNull();
    expect([...readLinkHosts({ LANGSMITH_ENDPOINT: "not a url" })]).toEqual(["github.com"]);
  });

  it("is GitHub and the configured LangSmith site, nothing else", () => {
    expect([...readLinkHosts({})]).toEqual(["github.com", "aws.smith.langchain.com"]);
    expect([
      ...readLinkHosts({ LANGSMITH_ENDPOINT: "https://eu.api.smith.langchain.com" }),
    ]).toEqual(["github.com", "eu.smith.langchain.com"]);
  });
});

describe("a URL from the API before it becomes a link", () => {
  const hosts = readLinkHosts({});

  it("stays a link when it is https on an expected host", () => {
    expect(allowedHref("https://github.com/weiii576/sales-agent-with-o11y/pull/12", hosts)).toBe(
      "https://github.com/weiii576/sales-agent-with-o11y/pull/12",
    );
    expect(allowedHref("https://aws.smith.langchain.com/o/a/projects/p/b", hosts)).toBe(
      "https://aws.smith.langchain.com/o/a/projects/p/b",
    );
  });

  it.each([
    "javascript:alert(document.cookie)",
    "JaVaScRiPt:alert(1)",
    " javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "http://github.com/weiii576/sales-agent-with-o11y/pull/12",
    "//github.com/weiii576",
    "/admin/cases",
    "https://github.com.evil.example/weiii576",
    "https://evil.example/github.com",
    "https://github.com@evil.example/",
    "https://user:password@github.com/",
    "https://github.com:8443/",
    "https://gist.github.com/weiii576",
    "https://smith.langchain.com/o/a",
    "https:\\\\evil.example\\github.com",
    "not a url",
    "",
  ])("is not a link: %s", (value) => {
    expect(allowedHref(value, hosts)).toBeNull();
  });
});
