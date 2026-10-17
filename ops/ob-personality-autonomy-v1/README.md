# OB personality autonomy overlay v1

Target: the deployed OB 3.6.14 native-lifecycle overlay with exact hashes in
`install.py`. It adds only a read-only, JSON candidate inspection operation to
native `I`; candidate creation, dream witnesses and promotion stay in OB's
existing implementation.

Install during an approved maintenance window:

```powershell
python ops/ob-personality-autonomy-v1/install.py <ob-runtime-src>
```

Restart OB after installation so FastMCP rebuilds the `I` schema. Then install
the matching Xinchao gateway overlay with
`ops/ob-native-lifecycle-v1/install_gateway_guard.py`, and restart Xinchao and
Relay in dependency order. Production deployment is not part of this commit.

Rollback uses a verified copy of the two pre-install native-lifecycle files:

```powershell
python ops/ob-personality-autonomy-v1/install.py <ob-runtime-src> --rollback-from <verified-native-src>
python ops/ob-native-lifecycle-v1/install_gateway_guard.py <xinchao-package> --rollback-from <verified-guarded-mcp-protocol.js>
```

Rollback code only; never replace the OB data volume. A candidate created before
rollback remains an ordinary OB candidate and must not be deleted to complete
the rollback.
