// A desktop build only shows the start screen (for trying it); the app is built for iOS (gen/apple).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    datafluss_mobile_lib::run()
}
