package com.ft.perftest;

import android.app.ActivityManager;
import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.Build;
import android.os.PowerManager;
import android.webkit.WebView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Locale;

class DeviceSnapshot {
    static JSONObject collect(Context context) throws JSONException {
        JSONObject device = new JSONObject();
        ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
        ActivityManager.MemoryInfo memoryInfo = new ActivityManager.MemoryInfo();
        if (am != null) {
            am.getMemoryInfo(memoryInfo);
        }
        device.put("manufacturer", Build.MANUFACTURER);
        device.put("model", Build.MODEL);
        device.put("api_level", Build.VERSION.SDK_INT);
        device.put("release", Build.VERSION.RELEASE);
        device.put("abi", Build.SUPPORTED_ABIS.length > 0 ? Build.SUPPORTED_ABIS[0] : "");
        JSONArray abis = new JSONArray();
        for (String abi : Build.SUPPORTED_ABIS) {
            abis.put(abi);
        }
        device.put("supported_abis", abis);
        device.put("memory_class_mb", am != null ? am.getMemoryClass() : 0);
        device.put("large_memory_class_mb", am != null ? am.getLargeMemoryClass() : 0);
        device.put("low_ram", am != null && am.isLowRamDevice());
        device.put("total_mem_mb", memoryInfo.totalMem / 1024 / 1024);
        device.put("cpu_core_count", Runtime.getRuntime().availableProcessors());
        device.put("webview_version", webViewVersion(context));
        return device;
    }

    static JSONObject environment(Context context) throws JSONException {
        JSONObject env = new JSONObject();
        PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        env.put("power_save_mode", Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP && pm != null && pm.isPowerSaveMode());
        env.put("low_power_mode", pm != null && pm.isPowerSaveMode());
        env.put("thermal_state", Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && pm != null
                ? pm.getCurrentThermalStatus() : JSONObject.NULL);
        ActivityManager am = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
        ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo();
        if (am != null) { am.getMemoryInfo(memory); env.put("avail_mem_mb", memory.availMem / 1024 / 1024); }
        env.put("locale", Locale.getDefault().toString());
        return env;
    }

    private static String webViewVersion(Context context) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                PackageInfo info = WebView.getCurrentWebViewPackage();
                return info == null ? "" : info.packageName + " " + info.versionName;
            }
            PackageInfo info = context.getPackageManager().getPackageInfo("com.google.android.webview", 0);
            return info.packageName + " " + info.versionName;
        } catch (Throwable throwable) {
            return "";
        }
    }
}
