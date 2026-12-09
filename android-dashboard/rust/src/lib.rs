#[cfg(any(target_os = "android", test))]
const HOST: &str = "iot-longsor.projectar.web.id";

#[cfg(any(target_os = "android", test))]
fn allowed_origin(scheme: Option<&str>, authority: Option<&str>) -> bool {
    let (Some(scheme), Some(authority)) = (scheme, authority) else {
        return false;
    };
    scheme.eq_ignore_ascii_case("https")
        && (authority.eq_ignore_ascii_case(HOST)
            || authority
                .strip_suffix(":443")
                .is_some_and(|host| host.eq_ignore_ascii_case(HOST)))
}

#[cfg(any(target_os = "android", test))]
fn back_offset(index: i32, current: Option<&str>, previous: Option<&str>) -> i32 {
    if index <= 0 {
        0
    } else if index > 1 && current == Some("/page") && previous == Some("/login") {
        // Sesi aktif membuat halaman /login langsung kembali ke /page.
        -2
    } else {
        -1
    }
}

#[cfg(target_os = "android")]
mod android {
    use super::{allowed_origin, back_offset, HOST};
    use jni::objects::{JClass, JString};
    use jni::sys::{jboolean, jint, jstring, JNI_FALSE, JNI_TRUE};
    use jni::JNIEnv;

    fn read_text(env: &mut JNIEnv<'_>, value: &JString<'_>) -> Option<String> {
        if value.is_null() {
            return None;
        }
        env.get_string(value).ok().map(Into::into)
    }

    #[no_mangle]
    pub extern "system" fn Java_id_web_projectar_longsor_MainActivity_dashboardUrl(
        env: JNIEnv<'_>,
        _class: JClass<'_>,
    ) -> jstring {
        match env.new_string(format!("https://{HOST}/")) {
            Ok(url) => url.into_raw(),
            Err(_) => std::ptr::null_mut(),
        }
    }

    #[no_mangle]
    pub extern "system" fn Java_id_web_projectar_longsor_MainActivity_isAllowedOrigin(
        mut env: JNIEnv<'_>,
        _class: JClass<'_>,
        scheme: JString<'_>,
        authority: JString<'_>,
    ) -> jboolean {
        let scheme = read_text(&mut env, &scheme);
        let authority = read_text(&mut env, &authority);
        if allowed_origin(scheme.as_deref(), authority.as_deref()) {
            JNI_TRUE
        } else {
            JNI_FALSE
        }
    }

    #[no_mangle]
    pub extern "system" fn Java_id_web_projectar_longsor_MainActivity_backOffset(
        mut env: JNIEnv<'_>,
        _class: JClass<'_>,
        index: jint,
        current: JString<'_>,
        previous: JString<'_>,
    ) -> jint {
        let current = read_text(&mut env, &current);
        let previous = read_text(&mut env, &previous);
        back_offset(index, current.as_deref(), previous.as_deref())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hanya_origin_https_dasbor() {
        assert!(allowed_origin(Some("https"), Some(HOST)));
        assert!(allowed_origin(
            Some("HTTPS"),
            Some("IOT-LONGSOR.PROJECTAR.WEB.ID:443")
        ));
        for authority in [
            "iot-longsor.projectar.web.id.evil.test",
            "iot-longsor.projectar.web.id@evil.test",
            "evil.test@iot-longsor.projectar.web.id",
            "iot-longsor.projectar.web.id:8443",
            "iot-longsor.projectar.web.id%2f",
        ] {
            assert!(!allowed_origin(Some("https"), Some(authority)));
        }
        assert!(!allowed_origin(Some("http"), Some(HOST)));
        assert!(!allowed_origin(None, None));
    }

    #[test]
    fn riwayat_login_teknisi_dilewati_jika_ada_halaman_warga() {
        assert_eq!(back_offset(2, Some("/page"), Some("/login")), -2);
        assert_eq!(back_offset(1, Some("/page"), Some("/login")), -1);
        assert_eq!(back_offset(2, Some("/page/pengaturan"), Some("/page")), -1);
        assert_eq!(back_offset(0, None, None), 0);
    }
}
