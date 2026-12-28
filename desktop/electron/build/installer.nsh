; UltimateDESIGN custom NSIS behavior (included via nsis.include):
; 1. First-time install lets the user choose any target drive/folder (e.g. D:\ or E:\).
; 2. Every subsequent upgrade (both manual Setup.exe double-click and in-app silent update)
;    automatically skips the install-mode and directory-picker pages and upgrades directly
;    into the previously selected installation directory on the original drive.
; 3. Uninstalling an older version removes files directly on the target drive instead of
;    cross-drive copying ~1.9 GB / 19,000+ Python files into C:\Users\<user>\AppData\Local\Temp.
; 4. Post-install deletes electron-builder's unused cached installer copy on C: drive
;    (%LOCALAPPDATA%\ultimatedesign-desktop-updater\installer.exe).

!ifndef BUILD_UNINSTALLER
  ; Treat an existing per-user or per-machine installation as an upgrade so
  ; `skipPageIfUpdated` skips MUI_PAGE_DIRECTORY (and license page) on manual
  ; Setup.exe re-runs, while brand-new installs still show the directory picker.
  !macro _isUpdatedOrExisting _a _b _t _f
    ${StdUtils.TestParameter} $R9 "updated"
    !if `${_t}` != ""
      StrCmp "$R9" "true" `${_t}` 0
      StrCmp "$hasPerUserInstallation" "1" `${_t}` 0
      StrCmp "$hasPerMachineInstallation" "1" `${_t}` `${_f}`
    !else
      StrCmp "$R9" "true" +3 0
      StrCmp "$hasPerUserInstallation" "1" +2 0
      StrCmp "$hasPerMachineInstallation" "1" 0 `${_f}`
    !endif
  !macroend
  !undef isUpdated
  !define isUpdated `"" isUpdatedOrExisting ""`

  ; Automatically reuse the existing installation scope on upgrades (skipping the
  ; "All users / Current user" selector) while keeping first-time install unchanged.
  !macro customInstallMode
    ${if} $hasPerUserInstallation == "1"
    ${andIf} $hasPerMachineInstallation == "0"
      StrCpy $isForceCurrentInstall "1"
    ${elseIf} $hasPerMachineInstallation == "1"
    ${andIf} $hasPerUserInstallation == "0"
      StrCpy $isForceMachineInstall "1"
    ${endIf}
  !macroend

  ; Restore preserved decoupled Python runtime packs back into the upgraded app directory
  ; (instant same-drive NTFS rename, 0 bytes copied) and reclaim electron-builder's unused
  ; cached installer copy on C: drive.
  !macro customInstall
    ${if} ${FileExists} "$INSTDIR\..\.ud-runtime-preserve\*.*"
      CreateDirectory "$INSTDIR\resources"
      RMDir /r "$INSTDIR\resources\runtime-packs"
      Rename "$INSTDIR\..\.ud-runtime-preserve" "$INSTDIR\resources\runtime-packs"
      ClearErrors
    ${endif}

    !ifdef APP_INSTALLER_STORE_FILE
      ${if} $installMode == "all"
        SetShellVarContext current
      ${endif}
      Delete "$LOCALAPPDATA\${APP_INSTALLER_STORE_FILE}"
      RMDir "$LOCALAPPDATA\ultimatedesign-desktop-updater"
      ClearErrors
      ${if} $installMode == "all"
        SetShellVarContext all
      ${endif}
    !endif
  !macroend
!endif

!ifdef BUILD_UNINSTALLER
  ; Suppress NSIS warning 6010 for electron-builder's unused un.atomicRMDir / un.restoreFiles
  ; when customRemoveFiles replaces them with fast same-drive removal.
  !pragma warning disable 6010
  !macro customRemoveFiles
    ${if} ${isUpdated}
      ; Preserve decoupled Python runtime packs on the SAME drive (instant NTFS rename)
      ; so shell upgrades never force re-downloading or re-copying the 1.1 GB Python runtime.
      ${if} ${FileExists} "$INSTDIR\resources\runtime-packs\*.*"
        RMDir /r "$INSTDIR\..\.ud-runtime-preserve"
        Rename "$INSTDIR\resources\runtime-packs" "$INSTDIR\..\.ud-runtime-preserve"
        ClearErrors
      ${endif}
    ${endif}
    SetOutPath $TEMP
    RMDir /r "$INSTDIR"
    ClearErrors
  !macroend
!endif
