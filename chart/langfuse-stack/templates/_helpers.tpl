{{- /*
Pod templates take these labels, without the chart version: a version label
there restarted every pod on each chart bump, and the in-cluster PostgreSQL's
emptyDir lost its database with it (seen on AKS, 2026-12-02).
*/}}
{{- define "langfuse.podLabels" -}}
{{- $custom := merge (deepCopy .Values.podLabels) (deepCopy .Values.commonLabels) -}}
{{- with (omit $custom "app.kubernetes.io/name" "app.kubernetes.io/instance" "app.kubernetes.io/component" "app.kubernetes.io/part-of" "app.kubernetes.io/version" "app.kubernetes.io/managed-by" "helm.sh/chart") }}
{{ toYaml . }}
{{- end }}
app.kubernetes.io/name: langfuse
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/part-of: langfuse-stack
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
{{- end -}}

{{- /*
Checksum of a ConfigMap template's data only. Hashing the whole rendered
object took in its helm.sh/chart label, so a chart version bump restarted
every pod that mounts it.
*/}}
{{- define "langfuse.configChecksum" -}}
{{- (include (print .root.Template.BasePath .template) .root | fromYaml).data | toJson | sha256sum -}}
{{- end -}}

{{- define "langfuse.labels" -}}
{{- with (omit .Values.commonLabels "app.kubernetes.io/name" "app.kubernetes.io/instance" "app.kubernetes.io/component" "app.kubernetes.io/part-of" "app.kubernetes.io/version" "app.kubernetes.io/managed-by" "helm.sh/chart") }}
{{ toYaml . }}
{{- end }}
app.kubernetes.io/name: langfuse
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/part-of: langfuse-stack
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
{{- end -}}

{{/* Require a digest and a non-floating tag; two-part tags are valid for PostgreSQL and Valkey. */}}
{{- define "langfuse.pinned" -}}
{{- $image := . -}}
{{- if not (regexMatch ":[0-9]+(\\.[0-9]+)+(-[A-Za-z0-9.]+)?@sha256:[a-f0-9]{64}$" $image) -}}
{{- fail (printf "image %q must have an exact tag and sha256 digest" $image) -}}
{{- end -}}
{{- $image -}}
{{- end -}}

{{- define "langfuse.s3Endpoint" -}}
{{- if .Values.objectStorage.inCluster.enabled -}}
{{- if and .Values.objectStorage.s3.endpoint (ne .Values.objectStorage.s3.endpoint "http://langfuse-object-store:8333") -}}
{{- fail "in-cluster object storage requires endpoint http://langfuse-object-store:8333" -}}
{{- end -}}
http://langfuse-object-store:8333
{{- else -}}{{ .Values.objectStorage.s3.endpoint }}{{- end -}}
{{- end -}}

{{- define "langfuse.s3Port" -}}
{{- $url := urlParse .Values.objectStorage.s3.endpoint -}}
{{- $parts := splitList ":" $url.host -}}
{{- if gt (len $parts) 1 -}}{{ last $parts }}{{- else if eq $url.scheme "http" -}}80{{- else -}}443{{- end -}}
{{- end -}}

{{- define "langfuse.postgresInCluster" -}}
{{- if eq .Values.postgres.mode "inCluster" -}}
true
{{- else if eq .Values.postgres.mode "external" -}}
{{- else -}}
{{- fail (printf "postgres.mode must be inCluster or external, got %q" .Values.postgres.mode) -}}
{{- end -}}
{{- end -}}

{{- define "langfuse.postgresHost" -}}
{{- if include "langfuse.postgresInCluster" . -}}
langfuse-postgres
{{- else -}}
{{- required "postgres.host is required when postgres.mode is external" .Values.postgres.host -}}
{{- end -}}
{{- end -}}

{{- define "langfuse.redisInCluster" -}}
{{- if eq .Values.redis.mode "inCluster" -}}
true
{{- else if eq .Values.redis.mode "external" -}}
{{- else -}}
{{- fail (printf "redis.mode must be inCluster or external, got %q" .Values.redis.mode) -}}
{{- end -}}
{{- end -}}

{{/* The in-cluster engine's image and server binary. */}}
{{- define "langfuse.redisImage" -}}
{{- if eq .Values.redis.engine "redis" -}}
{{ include "langfuse.pinned" .Values.images.redis }}
{{- else if eq .Values.redis.engine "valkey" -}}
{{ include "langfuse.pinned" .Values.images.valkey }}
{{- else -}}
{{- fail (printf "redis.engine must be redis or valkey, got %q" .Values.redis.engine) -}}
{{- end -}}
{{- end -}}

{{- define "langfuse.redisServer" -}}
{{- printf "%s-server" .Values.redis.engine -}}
{{- end -}}

{{- define "langfuse.redisHost" -}}
{{- if include "langfuse.redisInCluster" . -}}
langfuse-redis
{{- else -}}
{{- required "redis.host is required when redis.mode is external" .Values.redis.host -}}
{{- end -}}
{{- end -}}

{{/* Azure Managed Redis listens on 10000, TLS only. */}}
{{- define "langfuse.redisPort" -}}
{{- if include "langfuse.redisInCluster" . -}}6379{{- else -}}{{ .Values.redis.port }}{{- end -}}
{{- end -}}

{{- define "langfuse.blobEndpoint" -}}
{{- if .Values.objectStorage.azureBlob.endpoint -}}
{{- .Values.objectStorage.azureBlob.endpoint -}}
{{- else -}}
{{- printf "https://%s.blob.core.windows.net" (required "blob.accountName is required" .Values.objectStorage.azureBlob.accountName) -}}
{{- end -}}
{{- end -}}

{{/*
Host and port of the blob endpoint for the Cilium egress rule. A custom
endpoint (e.g. Azurite at http://host:10000/devstoreaccount1) carries a port
and a path; neither belongs in a toFQDNs name.
*/}}
{{- define "langfuse.blobHost" -}}
{{- (urlParse (include "langfuse.blobEndpoint" .)).host | splitList ":" | first -}}
{{- end -}}

{{- define "langfuse.blobPort" -}}
{{- $url := urlParse (include "langfuse.blobEndpoint" .) -}}
{{- $parts := splitList ":" $url.host -}}
{{- if gt (len $parts) 1 -}}
{{- last $parts -}}
{{- else if eq $url.scheme "http" -}}
80
{{- else -}}
443
{{- end -}}
{{- end -}}

{{/*
Hosts web (playground, connection save/test) and worker (LLM-as-a-judge) may
call, as a JSON list: llmEgressHosts plus every comma-separated entry of
llmConnectionWhitelistedHost, deduplicated. A host Langfuse is allowed to call
but the network blocks fails as a timeout, so the two lists stay joined.
*/}}
{{- define "langfuse.llmEgressHosts" -}}
{{- $hosts := list -}}
{{- range $host := concat .Values.llmEgressHosts (splitList "," (default "" .Values.llmConnectionWhitelistedHost)) -}}
{{- $host = trim $host -}}
{{- if $host -}}
{{- if not (regexMatch "^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$" $host) -}}
{{- fail (printf "LLM host %q must be a bare hostname (no scheme, port or path)" $host) -}}
{{- end -}}
{{- $hosts = append $hosts $host -}}
{{- end -}}
{{- end -}}
{{- $hosts | uniq | toJson -}}
{{- end -}}

{{/* The OIDC issuer. Plain HTTP would expose the client secret, so only an in-cluster issuer may use it. */}}
{{- define "langfuse.oidcIssuer" -}}
{{- $issuer := required "oidc.issuer is required when oidc.enabled" .Values.oidc.issuer -}}
{{- if not (regexMatch "^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]+)?(/[^?#]*)?$" $issuer) -}}
{{- fail (printf "oidc.issuer %q must be an http(s) URL without a query or fragment" $issuer) -}}
{{- end -}}
{{- if and (hasPrefix "http://" $issuer) (not .Values.oidc.inClusterIssuer.namespace) -}}
{{- fail (printf "oidc.issuer %q must use https unless oidc.inClusterIssuer.namespace is set" $issuer) -}}
{{- end -}}
{{- $issuer -}}
{{- end -}}

{{- define "langfuse.oidcHost" -}}
{{- $url := urlParse (include "langfuse.oidcIssuer" .) -}}
{{- splitList ":" $url.host | first -}}
{{- end -}}

{{- define "langfuse.oidcPort" -}}
{{- $url := urlParse (include "langfuse.oidcIssuer" .) -}}
{{- $parts := splitList ":" $url.host -}}
{{- if gt (len $parts) 1 -}}{{ last $parts }}{{- else if eq $url.scheme "http" -}}80{{- else -}}443{{- end -}}
{{- end -}}

{{- define "langfuse.scheduling" -}}
{{- with .Values.nodeSelector }}
nodeSelector:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.tolerations }}
tolerations:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.affinity }}
affinity:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "langfuse.secretEnv" -}}
- name: {{ .name }}
  valueFrom:
    secretKeyRef:
      name: {{ .root.Values.existingSecret }}
      key: {{ .key }}
{{- end -}}

{{/* Environment shared by web and worker; both need the full dependency set. */}}
{{- define "langfuse.appEnv" -}}
{{- $root := . -}}
{{- $k := .Values.secretKeys -}}
{{- include "langfuse.secretEnv" (dict "root" $root "name" "DATABASE_URL" "key" $k.databaseUrl) }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" "SALT" "key" $k.salt) }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" "ENCRYPTION_KEY" "key" $k.encryptionKey) }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" "CLICKHOUSE_PASSWORD" "key" $k.clickhousePassword) }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" "REDIS_AUTH" "key" $k.redisAuth) }}
{{- if eq .Values.objectStorage.mode "azureBlob" }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" "LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY" "key" $k.blobAccountKey) }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" "LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY" "key" $k.blobAccountKey) }}
{{- else if eq .Values.objectStorage.mode "s3" }}
{{- range $purpose := list "EVENT_UPLOAD" "MEDIA_UPLOAD" "BATCH_EXPORT" }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" (printf "LANGFUSE_S3_%s_ACCESS_KEY_ID" $purpose) "key" $k.s3AccessKeyId) }}
{{ include "langfuse.secretEnv" (dict "root" $root "name" (printf "LANGFUSE_S3_%s_SECRET_ACCESS_KEY" $purpose) "key" $k.s3SecretAccessKey) }}
{{- end }}
{{- else }}{{ fail "objectStorage.mode must be s3 or azureBlob" }}{{- end }}
- name: HOME
  value: /tmp
{{- end -}}

{{/*
Block until every dependency accepts TCP. Langfuse web runs Prisma and
ClickHouse migrations at boot and exits if PostgreSQL is not reachable at
that moment (platform lesson, 2026-05-21).
*/}}
{{- define "langfuse.waitForDependencies" -}}
- name: wait-for-dependencies
  image: {{ include "langfuse.pinned" .Values.images.wait }}
  command:
    - sh
    - -ec
    - |
      for target in \
        "{{ include "langfuse.postgresHost" . }}:{{ .Values.postgres.port }}" \
        "langfuse-clickhouse:9000" \
        "langfuse-clickhouse:8123" \
        "{{ include "langfuse.redisHost" . }}:{{ include "langfuse.redisPort" . }}"; do
        host="${target%:*}"; port="${target##*:}"
        until nc -z -w 2 "${host}" "${port}"; do
          echo "waiting for ${target}"
          sleep 2
        done
        echo "${target} reachable"
      done
  resources:
    requests:
      cpu: 5m
      memory: 8Mi
    limits:
      cpu: 50m
      memory: 32Mi
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    runAsGroup: 65532
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: ["ALL"]
{{- end -}}

{{- /*
The worker runs its background migrations once, at startup. Started before
the database was migrated, it read tables that did not exist yet and never ran
a background migration (seen on AKS, 2026-12-02). Waiting for web's health was
not enough: during an upgrade the old, healthy web pod answered before the new
one had migrated. So the worker asks the database itself, using the web image's
own Prisma CLI and migrations: `prisma migrate status` exits 0 only once every
migration that web version ships is applied.
*/}}
{{- define "langfuse.waitForMigrations" -}}
- name: wait-for-migrations
  image: {{ include "langfuse.pinned" .Values.images.web }}
  workingDir: /app
  command:
    - sh
    - -ec
    - |
      export DIRECT_URL="${DIRECT_URL:-${DATABASE_URL}}"
      until prisma migrate status --schema=./packages/shared/prisma/schema.prisma >/dev/null 2>&1; do
        echo "waiting for the database migrations of {{ .Values.images.web }}"
        sleep 5
      done
      echo "database schema is up to date"
  envFrom:
    - configMapRef:
        name: langfuse-env
  env:
    {{- include "langfuse.appEnv" . | nindent 4 }}
  resources:
    requests:
      cpu: 50m
      memory: 128Mi
    limits:
      cpu: 500m
      memory: 384Mi
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    runAsGroup: 65532
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: ["ALL"]
  volumeMounts:
    - name: tmp
      mountPath: /tmp
{{- end -}}

{{/* "true" when the user-password hook Job runs: for the first user's password, init.users, or both. */}}
{{- define "langfuse.userHook" -}}
{{- if or .Values.init.syncUserPassword .Values.init.users }}true{{ end -}}
{{- end -}}

{{/* The init.users container of the user-password hook Job. Passwords come from init.usersSecret, one key per listed user. */}}
{{- define "langfuse.usersContainer" -}}
- name: users
  # The web image: it has the password hash and database libraries.
  image: {{ include "langfuse.pinned" .Values.images.web }}
  workingDir: /app/web
  command:
    - node
    - -e
    - |
      {{- .Files.Get "files/sync-users.js" | nindent 6 }}
  env:
    - name: LANGFUSE_SYNC_USERS
      value: run
    - name: LANGFUSE_INIT_ORG_ID
      value: {{ .Values.init.orgId | quote }}
    - name: LANGFUSE_USERS
      value: {{ toJson .Values.init.users | quote }}
    {{- range $index, $user := .Values.init.users }}
    {{- with $user.passwordKey }}
    - name: LANGFUSE_USER_PASSWORD_{{ $index }}
      valueFrom:
        secretKeyRef:
          name: {{ required "init.usersSecret is required when a user in init.users has a passwordKey" $.Values.init.usersSecret }}
          key: {{ . }}
    {{- end }}
    {{- end }}
    {{- include "langfuse.secretEnv" (dict "root" . "name" "DATABASE_URL" "key" .Values.secretKeys.databaseUrl) | nindent 4 }}
  resources:
    requests:
      cpu: 10m
      memory: 96Mi
    limits:
      cpu: 500m
      memory: 256Mi
  securityContext:
    privileged: false
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: ["ALL"]
  volumeMounts:
    - name: tmp
      mountPath: /tmp
{{- end -}}
