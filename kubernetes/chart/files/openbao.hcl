ui           = false
api_addr     = "http://openbao:8200"
cluster_addr = "http://127.0.0.1:8201"

storage "raft" {
  path    = "/openbao/data"
  node_id = "openbao-0"
}

# TODO before this runs on more than one machine: TLS.
listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}

seal "static" {
  current_key_id = "1"
  current_key    = "file:///openbao/seal/key"
}

# Every request is logged, with secret values hashed.
audit "file" "stdout" {
  description = "to the pod log"
  options {
    file_path = "stdout"
  }
}

# Runs once, on the first start. The root token is thrown away afterwards.
initialize "factory" {
  request "store" {
    operation = "update"
    path      = "sys/mounts/secret"
    data      = { type = "kv", options = { version = "2" } }
  }
  request "login" {
    operation = "update"
    path      = "sys/auth/kubernetes"
    data      = { type = "kubernetes" }
  }
  request "login-config" {
    operation = "update"
    path      = "auth/kubernetes/config"
    data      = { kubernetes_host = "https://kubernetes.default.svc" }
  }
  # Only for applying kubernetes/openbao/setup.sh, which holds all other access rules.
  request "admin-policy" {
    operation = "update"
    path      = "sys/policies/acl/admin"
    data      = { policy = "path \"sys/policies/acl/*\" { capabilities = [\"create\", \"update\"] } path \"auth/kubernetes/role/*\" { capabilities = [\"create\", \"update\"] } path \"secret/config\" { capabilities = [\"create\", \"update\"] }" }
  }
  request "admin" {
    operation = "update"
    path      = "auth/kubernetes/role/admin"
    data = {
      bound_service_account_names      = "openbao-admin"
      bound_service_account_namespaces = "factory"
      audience                         = "openbao"
      token_policies                   = "admin"
      token_ttl                        = "5m"
    }
  }
}
