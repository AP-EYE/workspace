@echo off
cd /d "%~dp0"
if not defined AP_EYE_DATABASE_URL set "AP_EYE_DATABASE_URL=postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/ap_eye"
set "AP_EYE_GATEWAY_LOG=%~dp0.runtime\target-gateway\logs\access.log"
if not defined AP_EYE_TRAFFIC_SOURCE set "AP_EYE_TRAFFIC_SOURCE=Local target app"
python -m ap_eye.ops
