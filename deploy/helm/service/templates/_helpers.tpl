{{- define "svc.name" -}}{{ required "name is required" .Values.name }}{{- end -}}

{{- define "svc.labels" -}}
app: {{ include "svc.name" . }}
app.kubernetes.io/name: {{ include "svc.name" . }}
app.kubernetes.io/part-of: payment-orchestrator
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Values.image.tag | default .Chart.AppVersion | quote }}
payorch.io/zone: {{ .Values.zone }}
{{- range .Values.controls }}
ctrl.payorch.io/{{ . | replace "_" "-" }}: "true"
{{- end }}
{{- end -}}

{{- define "svc.selector" -}}
app: {{ include "svc.name" . }}
{{- end -}}

{{- define "svc.image" -}}
{{- $r := required "image.repository is required" .Values.image.repository -}}
{{- if .Values.image.digest -}}{{ $r }}@{{ .Values.image.digest }}{{- else -}}{{ $r }}:{{ required "image.tag or image.digest is required" .Values.image.tag }}{{- end -}}
{{- end -}}
