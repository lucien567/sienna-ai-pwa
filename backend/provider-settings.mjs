import { readFileSync, writeFileSync, renameSync } from "node:fs";

// Local backend-only overrides. Environment settings remain the initial defaults.
export function createProviderSettings({ filePath, configs, agent, mind, createAdapter, requiredProvider }) {
  let saved = {};
  try { saved = JSON.parse(readFileSync(filePath, "utf8")); }
  catch (error) { if (error.code !== "ENOENT") throw new Error("Cannot read provider settings"); }
  const effective = provider => ({ ...configs[provider], ...saved[provider] });
  if (requiredProvider) createAdapter({ provider: requiredProvider, ...effective(requiredProvider) });
  const install = provider => {
    const config = effective(provider);
    const configured = provider === "claude_code_cli" || (config.baseUrl && config.apiKey && config.model);
    if (configured) {
      const adapter = createAdapter({ provider, ...config });
      agent.providers[provider] = mind ? { ...adapter, ...mind } : adapter;
    }
  };
  for (const provider of Object.keys(configs)) install(provider);
  return {
    get() {
      return Object.keys(configs).map(provider => {
        const config = effective(provider);
        return {
          provider_id: provider,
          base_url: config.baseUrl || "",
          model: config.model || "",
          api_key_configured: Boolean(config.apiKey),
          ready: Boolean(agent.providers[provider]),
          memory_configured: Boolean(mind),
        };
      });
    },
    update(provider, body) {
      const invalid = message => { const error = new Error(message); error.status = 400; throw error; };
      if (!["anthropic_compatible", "openai_compatible"].includes(provider)) invalid("unsupported provider_id");
      if (!body || typeof body !== "object" || Array.isArray(body)) invalid("settings must be an object");
      if (Object.keys(body).some(key => !["base_url", "api_key", "model"].includes(key))) invalid("unsupported setting");
      const previous = effective(provider);
      const config = {};
      for (const [field, property, limit] of [["base_url", "baseUrl", 2048], ["api_key", "apiKey", 8192], ["model", "model", 200]]) {
        if (typeof body[field] !== "string" && !(field === "api_key" && body[field] === undefined)) invalid(`${field} is required`);
        config[property] = field === "api_key" && !body[field]?.trim() ? previous.apiKey : body[field]?.trim();
        if (!config[property]) invalid(`${field} is required`);
        if (config[property].length > limit || /[\r\n]/.test(config[property])) invalid(`invalid ${field}`);
      }
      let url;
      try { url = new URL(config.baseUrl); } catch { invalid("invalid base_url"); }
      const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
      if ((url.protocol !== "https:" && !(local && url.protocol === "http:")) || url.username || url.password || url.search || url.hash) {
        invalid("base_url must use HTTPS (or local HTTP), without credentials, query or fragment");
      }
      if (previous.apiKey && previous.baseUrl !== config.baseUrl && !body.api_key?.trim()) {
        invalid("api_key must be re-entered when base_url changes");
      }
      const adapter = createAdapter({ provider, ...config });
      const next = { ...saved, [provider]: config };
      // Atomic replacement prevents a partial settings file after interruption.
      writeFileSync(`${filePath}.tmp`, JSON.stringify(next, null, 2), { mode: 0o600 });
      renameSync(`${filePath}.tmp`, filePath);
      saved = next;
      agent.providers[provider] = mind ? { ...adapter, ...mind } : adapter;
      return this.get();
    },
  };
}
