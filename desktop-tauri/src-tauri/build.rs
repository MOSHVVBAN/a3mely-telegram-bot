fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&[
                "get_version",
                "is_paired",
                "get_paired_user_id",
                "auto_pair_with_code",
                "set_call_mode",
                "resize_call_pill",
                "execute_local_command",
                "get_capabilities",
                "get_desktop_settings",
                "set_startup_enabled",
                "set_privacy_mode",
                "set_clipboard_watch",
                "show_notification",
                "start_native_mic",
                "stop_native_mic",
                "set_native_mic_muted",
                "check_update",
            ]),
        ),
    )
    .expect("failed to run tauri-build");
}
