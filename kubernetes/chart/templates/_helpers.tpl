{{- define "locked" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: {drop: [ALL]}
{{- end -}}
{{- define "appEnv" -}}
- {name: JIRA_SERVICE_ACCOUNT_ID, value: {{ .Values.jira.serviceAccountId | quote }}}
- {name: JIRA_URL, value: {{ .Values.jira.url | quote }}}
- {name: PROJECTS, value: {{ .Values.projects | toJson | quote }}}
- {name: TEAMS, value: {{ .Values.teams | toJson | quote }}}
- {name: PEOPLE_FILE, value: /config/people.json}
- {name: TEMPORAL_ADDRESS, value: "temporal:7233"}
- name: FACTORY_DB_PASSWORD
  valueFrom: {secretKeyRef: {name: {{ .Values.secretName }}, key: factory-db-password}}
- {name: DATABASE_URL, value: "postgresql://factory:$(FACTORY_DB_PASSWORD)@postgres:5432/factory"}
{{- end -}}
{{- define "secretEnv" -}}
- name: {{ index . 1 }}
  valueFrom: {secretKeyRef: {name: {{ (index . 0).Values.secretName }}, key: {{ index . 2 }}}}
{{- end -}}
