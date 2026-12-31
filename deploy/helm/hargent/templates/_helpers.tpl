{{- define "hargent.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "hargent.labels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "hargent.selector" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "hargent.image" -}}
{{ required "image.repository: the image built from deploy/Dockerfile" .Values.image.repository }}:{{ .Values.image.tag | default .Chart.AppVersion }}
{{- end -}}

{{- define "hargent.secret" -}}
{{- required "existingSecret: the Secret with HARGENT_SECRET_KEY, HARGENT_DATABASE_URL and HARGENT_REDIS_URL" .Values.existingSecret -}}
{{- end -}}

{{- define "hargent.configMap" -}}
{{- if .Values.existingConfigMap -}}
{{ .Values.existingConfigMap }}
{{- else if .Values.config -}}
{{ include "hargent.fullname" . }}-config
{{- end -}}
{{- end -}}

{{/* Environment of every Hargent container. */}}
{{- define "hargent.env" -}}
- name: HARGENT_ENV
  value: production
- name: HARGENT_EXECUTOR
  value: worker
- name: HARGENT_AUTO_MIGRATE
  value: {{ (not .Values.migrations.enabled) | quote }}
- name: HARGENT_PUBLIC_URL
  value: {{ .Values.publicUrl | quote }}
{{- if include "hargent.configMap" . }}
- name: HARGENT_CONFIG
  value: /app/hargent.yaml
{{- end }}
{{- range $name, $value := .Values.env }}
- name: {{ $name }}
  value: {{ $value | quote }}
{{- end }}
{{- end -}}

{{/* The pod parts every Hargent container shares: secret, config, data folder. */}}
{{- define "hargent.container" -}}
image: {{ include "hargent.image" . }}
imagePullPolicy: {{ .Values.image.pullPolicy }}
securityContext: {{- toYaml .Values.securityContext | nindent 2 }}
envFrom:
  - secretRef:
      name: {{ include "hargent.secret" . }}
volumeMounts:
  - {name: data, mountPath: /data}
  - {name: tmp, mountPath: /tmp}
{{- if include "hargent.configMap" . }}
  - {name: config, mountPath: /app/hargent.yaml, subPath: hargent.yaml, readOnly: true}
{{- end }}
{{- end -}}

{{- define "hargent.volumes" -}}
- {name: data, emptyDir: {}}
- {name: tmp, emptyDir: {}}
{{- if include "hargent.configMap" . }}
- name: config
  configMap:
    name: {{ include "hargent.configMap" . }}
{{- end }}
{{- end -}}

{{- define "hargent.healthProbe" -}}
exec:
  command: [hargent, health]
periodSeconds: {{ .Values.probes.periodSeconds }}
timeoutSeconds: {{ .Values.probes.timeoutSeconds }}
failureThreshold: {{ .Values.probes.failureThreshold }}
{{- end -}}

{{- define "hargent.pod" -}}
{{- with .root.Values.imagePullSecrets }}
imagePullSecrets: {{- toYaml . | nindent 2 }}
{{- end }}
securityContext: {{- toYaml .root.Values.podSecurityContext | nindent 2 }}
{{- with .part.nodeSelector }}
nodeSelector: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .part.tolerations }}
tolerations: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .part.affinity }}
affinity: {{- toYaml . | nindent 2 }}
{{- end }}
volumes: {{- include "hargent.volumes" .root | nindent 2 }}
{{- end -}}
