# Official SIWC authorization implementation

`oauth.js` and `errors.js` are unmodified compiled files from OpenAI's
[sign-in-with-chatgpt-devkit](https://github.com/openai/sign-in-with-chatgpt-devkit),
commit `0a36fefeb913055c8c7a1a29b63d82b96b2e841a`, `packages/local/src`.
Compiled with TypeScript 5.9.3 using the upstream tsconfig (the TypeScript 7
native compiler does not support Android). The trailing source-map references
are upstream output; maps are not needed at runtime.

License: Sign-in with ChatGPT DevKit Noncommercial License v1.0, included in
`LICENSE`. This is not MIT code. Home uses it for a local personal project.
OAuth, PKCE, callback state, OIDC signature/audience/issuer/nonce validation,
refresh identity checks, and revocation remain upstream implementations.

Home's bridge calls these functions directly and uses the protected local-file
credential storage documented in the official SIWC sign-in guide (directory
0700, atomic files 0600). It does not use the Electron OS-keychain storage
adapter. Tokens never cross the bridge's stdout protocol.
