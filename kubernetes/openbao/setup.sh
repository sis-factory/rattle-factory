# Who may do what in OpenBao. Runs inside its pod on every ./cluster up, so a change here reaches
# clusters that already exist. JWT is put in front by ./cluster.
set -eu
BAO_TOKEN="$(printf %s "$JWT" | bao write -field=token auth/kubernetes/login role=admin jwt=-)"
export BAO_TOKEN  # on its own line, so that a failed login stops the script

# Keep no old versions: a replaced sign-in or key should be gone.
bao write secret/config max_versions=1 >/dev/null

policy() { bao policy write "$1" - >/dev/null; }
policy worker <<'P'
path "secret/data/factory" { capabilities = ["read"] }
path "secret/data/people/*" { capabilities = ["read", "update"] }
path "secret/metadata/people/*" { capabilities = ["delete"] }
P
# The page people sign in on can store a sign-in, and can't read any.
policy linker <<'P'
path "secret/data/people/*" { capabilities = ["create", "update"] }
P
# Whoever administers the cluster may set values, and can't read them back.
policy settings-writer <<'P'
path "secret/data/factory" { capabilities = ["create", "update", "patch"] }
P
for name in worker linker settings-writer; do
  bao write "auth/kubernetes/role/$name" bound_service_account_names="$name" \
    bound_service_account_namespaces=factory audience=openbao token_policies="$name" \
    token_ttl=5m >/dev/null
done
