package com.tod4s3.admin;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputFilter;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.InputMethodManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.widget.Button;
import android.widget.EditText;
import android.widget.GridLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import javax.net.ssl.HttpsURLConnection;

public final class MainActivity extends Activity {
    private static final String API_BASE = "https://tod4s3pro6-production-6bad28b2.up.railway.app";
    private static final String PREFS = "tod4s3_admin_private";
    private static final String PREF_TOKEN = "admin_token";
    private static final String PREF_DEVICE = "installation_id";
    private static final int NAVY = 0xFF101525;
    private static final int SURFACE = 0xFF192238;
    private static final int SURFACE_2 = 0xFF202C45;
    private static final int INDIGO = 0xFF8172FF;
    private static final int GOLD = 0xFFE7BD70;
    private static final int WHITE = 0xFFF4F5FA;
    private static final int MUTED = 0xFFAAB3C8;
    private static final int MINT = 0xFF64D7BD;
    private static final int RED = 0xFFFF8C91;

    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private String token;
    private String deviceId;
    private JSONArray sections = new JSONArray();
    private JSONObject selectedSection;
    private JSONObject sectionData;
    private LinearLayout page;
    private LinearLayout content;
    private ProgressBar progress;
    private TextView errorView;
    private boolean busy;

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setStatusBarColor(NAVY);
        getWindow().setNavigationBarColor(NAVY);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        token = prefs.getString(PREF_TOKEN, null);
        deviceId = prefs.getString(PREF_DEVICE, null);
        if (deviceId == null || deviceId.trim().isEmpty()) {
            deviceId = UUID.randomUUID().toString();
            prefs.edit().putString(PREF_DEVICE, deviceId).apply();
        }
        buildShell(false);
        if (token == null || token.isEmpty()) showLogin(null);
        else loadMe(true);
    }

    @Override
    protected void onDestroy() {
        network.shutdownNow();
        super.onDestroy();
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private void buildShell(boolean authenticated) {
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackgroundColor(NAVY);
        setContentView(page);
        if (Build.VERSION.SDK_INT >= 35) {
            page.setOnApplyWindowInsetsListener((view, insets) -> {
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
                return insets;
            });
        }

        LinearLayout toolbar = new LinearLayout(this);
        toolbar.setGravity(Gravity.CENTER_VERTICAL);
        toolbar.setPadding(dp(22), dp(16), dp(18), dp(12));
        TextView brand = text("Tod4S3 Admin", 23, WHITE, true);
        brand.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1));
        toolbar.addView(brand);
        if (authenticated) {
            Button refresh = button("↻", false);
            refresh.setContentDescription("Refrescar");
            refresh.setMinWidth(dp(48));
            refresh.setOnClickListener(v -> refreshCurrent());
            toolbar.addView(refresh);
            Button logout = button("Salir", true);
            logout.setOnClickListener(v -> logout());
            toolbar.addView(logout);
        }
        page.addView(toolbar);
        TextView subtitle = text(authenticated ? "Administración segura" : "Panel privado de administración", 13, MUTED, false);
        subtitle.setPadding(dp(22), 0, dp(22), dp(10));
        page.addView(subtitle);

        progress = new ProgressBar(this);
        progress.setIndeterminate(true);
        progress.setVisibility(View.GONE);
        LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams(dp(26), dp(26));
        pp.gravity = Gravity.CENTER_HORIZONTAL;
        pp.bottomMargin = dp(8);
        page.addView(progress, pp);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(20), dp(8), dp(20), dp(26));
        scroll.addView(content, new ScrollView.LayoutParams(-1, -2));
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        errorView = text("", 14, RED, false);
        errorView.setPadding(dp(20), dp(8), dp(20), dp(8));
        errorView.setVisibility(View.GONE);
        page.addView(errorView);
    }

    private void showLogin(String error) {
        token = null;
        selectedSection = null;
        sectionData = null;
        buildShell(false);
        addGap(content, 18);
        TextView title = text("Acceso de administrador", 24, WHITE, true);
        content.addView(title);
        addGap(content, 8);
        content.addView(text("Conecta esta instalación con un código temporal de emparejamiento.", 15, MUTED, false));
        addGap(content, 22);

        LinearLayout steps = cardColumn();
        steps.addView(text("Antes de continuar", 17, GOLD, true));
        addGap(steps, 10);
        steps.addView(text("1. Abre en privado el bot de Telegram que administra tu servicio.\n\n2. Envía el comando /adminapp para recibir un código temporal de 8 caracteres.\n\n3. Introduce el código aquí. No lo compartas ni lo envíes por canales públicos; se usa solo para este emparejamiento y no se guarda en el dispositivo.", 14, WHITE, false));
        content.addView(steps, fullWidth());
        addGap(content, 18);
        content.addView(text("Código de emparejamiento", 14, MUTED, true));
        addGap(content, 7);
        EditText code = new EditText(this);
        code.setSingleLine(true);
        code.setHint("8 caracteres");
        code.setHintTextColor(0xFF77829A);
        code.setTextColor(WHITE);
        code.setLetterSpacing(0.12f);
        code.setTextSize(19);
        code.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD);
        code.setFilters(new InputFilter[]{new InputFilter.LengthFilter(8)});
        code.setPadding(dp(15), dp(13), dp(15), dp(13));
        code.setBackground(round(SURFACE_2, 14, 0xFF35415D, 1));
        content.addView(code, fullWidth());
        addGap(content, 14);
        Button pair = button("Emparejar dispositivo", false);
        pair.setOnClickListener(v -> {
            String entered = code.getText().toString().trim();
            if (entered.length() != 8) {
                showError("El código debe tener exactamente 8 caracteres.");
                return;
            }
            hideKeyboard(code);
            JSONObject body = new JSONObject();
            try {
                body.put("code", entered);
                body.put("device_id", deviceId);
            } catch (JSONException ignored) { }
            entered = null;
            pairDevice(body);
        });
        content.addView(pair, fullWidth());
        addGap(content, 12);
        if (error != null && !error.trim().isEmpty()) showError(error);
    }

    private void pairDevice(JSONObject body) {
        setBusy(true);
        request("POST", "/api/admin/pair", null, body, result -> {
            setBusy(false);
            if (!result.optBoolean("ok", false)) {
                showError(result.optString("error", "No se pudo emparejar el dispositivo."));
                return;
            }
            String received = result.optString("token", "");
            if (received.isEmpty()) {
                showError("El servidor no devolvió un token de sesión válido.");
                return;
            }
            token = received;
            prefs.edit().putString(PREF_TOKEN, token).apply();
            selectedSection = null;
            sectionData = null;
            loadMe(true);
        }, failure -> {
            setBusy(false);
            showError(failure.getMessage());
        });
    }

    private void loadMe(boolean showProgress) {
        if (token == null) {
            showLogin(null);
            return;
        }
        if (showProgress) setBusy(true);
        request("GET", "/api/admin/me", token, null, result -> {
            setBusy(false);
            if (!result.optBoolean("ok", false)) {
                String reason = result.optString("error", "La sesión ya no es válida.");
                clearToken();
                showLogin(reason);
                return;
            }
            JSONArray available = result.optJSONArray("sections");
            sections = available == null ? new JSONArray() : available;
            if (selectedSection != null && !sectionExists(selectedSection.optString("id"))) {
                selectedSection = null;
                sectionData = null;
            }
            if (selectedSection == null && sections.length() > 0) selectedSection = sections.optJSONObject(0);
            if (selectedSection == null) {
                buildShell(true);
                showEmptySections();
            } else if (sectionData != null && selectedSection.optString("id").equals(sectionData.optString("id"))) {
                renderDashboard(result);
            } else {
                loadSection(selectedSection.optString("id"), result);
            }
        }, failure -> {
            setBusy(false);
            if (failure.code == 401 || failure.code == 403) {
                clearToken();
                showLogin("La sesión ha caducado. Solicita un nuevo código de emparejamiento.");
            } else {
                showError(failure.getMessage());
                addRetryIfMissing(() -> loadMe(true));
            }
        });
    }

    private boolean sectionExists(String id) {
        for (int i = 0; i < sections.length(); i++) {
            JSONObject item = sections.optJSONObject(i);
            if (item != null && id.equals(item.optString("id"))) return true;
        }
        return false;
    }

    private void loadSection(String id, JSONObject me) {
        setBusy(true);
        try {
            String encoded = URLEncoder.encode(id, "UTF-8");
            request("GET", "/api/admin/section?name=" + encoded, token, null, result -> {
                setBusy(false);
                if (!result.optBoolean("ok", false)) {
                    showError(result.optString("error", "No se pudo cargar esta sección."));
                    addRetryIfMissing(() -> loadSection(id, me));
                    return;
                }
                sectionData = result;
                renderDashboard(me);
            }, failure -> {
                setBusy(false);
                if (failure.code == 401 || failure.code == 403) {
                    clearToken();
                    showLogin("La sesión ha caducado. Solicita un nuevo código de emparejamiento.");
                } else {
                    showError(failure.getMessage());
                    addRetryIfMissing(() -> loadSection(id, me));
                }
            });
        } catch (Exception e) {
            setBusy(false);
            showError("No se pudo preparar la solicitud de sección.");
        }
    }

    private void renderDashboard(JSONObject me) {
        buildShell(true);
        content.addView(text("Panel de control", 23, WHITE, true));
        addGap(content, 4);
        String role = me.optString("role", "admin");
        String userId = me.has("user_id") ? me.optString("user_id") : "—";
        content.addView(text("Acceso " + role + "  ·  Usuario " + userId, 13, MUTED, false));
        addGap(content, 18);

        if (sections.length() > 0) {
            content.addView(text("Secciones disponibles", 17, GOLD, true));
            addGap(content, 9);
            GridLayout grid = new GridLayout(this);
            int columns = getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE ? 2 : 2;
            grid.setColumnCount(columns);
            grid.setUseDefaultMargins(false);
            for (int i = 0; i < sections.length(); i++) {
                JSONObject item = sections.optJSONObject(i);
                if (item == null) continue;
                final JSONObject section = item;
                String label = section.optString("title", section.optString("id", "Sección"));
                TextView tile = text(label, 15, WHITE, true);
                tile.setGravity(Gravity.CENTER_VERTICAL);
                tile.setPadding(dp(14), dp(15), dp(14), dp(15));
                tile.setBackground(round(section == selectedSection || section.optString("id").equals(selectedSection.optString("id")) ? 0xFF302B5A : SURFACE, 14, 0xFF35415D, 1));
                tile.setOnClickListener(v -> {
                    if (!section.optString("id").equals(selectedSection.optString("id"))) {
                        selectedSection = section;
                        sectionData = null;
                        loadSection(section.optString("id"), me);
                    }
                });
                GridLayout.LayoutParams gp = new GridLayout.LayoutParams();
                gp.width = 0;
                gp.height = -2;
                gp.columnSpec = GridLayout.spec(i % columns, 1f);
                gp.rowSpec = GridLayout.spec(i / columns);
                gp.setMargins(dp(3), dp(3), dp(3), dp(3));
                grid.addView(tile, gp);
            }
            content.addView(grid, fullWidth());
        }

        if (sectionData != null) {
            addGap(content, 18);
            TextView heading = text(sectionData.optString("title", selectedSection.optString("title", "Sección")), 21, WHITE, true);
            content.addView(heading);
            String summary = sectionData.optString("summary", "");
            if (!summary.isEmpty()) {
                addGap(content, 5);
                content.addView(text(summary, 14, MUTED, false));
            }
            addGap(content, 12);
            JSONArray items = sectionData.optJSONArray("items");
            if (items != null && items.length() > 0) renderItems(items);
            JSONArray actions = sectionData.optJSONArray("actions");
            if (actions != null && actions.length() > 0) {
                addGap(content, 17);
                content.addView(text("Acciones", 17, GOLD, true));
                addGap(content, 8);
                renderActions(actions);
            }
        }
    }

    private void renderItems(JSONArray items) {
        int columns = getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE ? 2 : 1;
        GridLayout grid = new GridLayout(this);
        grid.setColumnCount(columns);
        for (int i = 0; i < items.length(); i++) {
            JSONObject item = items.optJSONObject(i);
            if (item == null) continue;
            LinearLayout tile = cardColumn();
            tile.addView(text(item.optString("label", "Dato"), 13, MUTED, true));
            addGap(tile, 5);
            tile.addView(text(item.optString("value", "—"), 20, WHITE, true));
            String detail = item.optString("detail", "");
            if (!detail.isEmpty()) {
                addGap(tile, 4);
                tile.addView(text(detail, 12, MUTED, false));
            }
            GridLayout.LayoutParams gp = new GridLayout.LayoutParams();
            gp.width = 0;
            gp.height = -2;
            gp.columnSpec = GridLayout.spec(i % columns, 1f);
            gp.rowSpec = GridLayout.spec(i / columns);
            gp.setMargins(dp(3), dp(3), dp(3), dp(3));
            grid.addView(tile, gp);
        }
        content.addView(grid, fullWidth());
    }

    private void renderActions(JSONArray actions) {
        for (int i = 0; i < actions.length(); i++) {
            JSONObject action = actions.optJSONObject(i);
            if (action == null) continue;
            final JSONObject spec = action;
            boolean danger = action.optBoolean("danger", false);
            Button actionButton = button(action.optString("label", "Acción"), danger);
            LinearLayout.LayoutParams lp = fullWidth();
            lp.bottomMargin = dp(8);
            content.addView(actionButton, lp);
            actionButton.setOnClickListener(v -> openActionForm(spec));
        }
    }

    private void openActionForm(JSONObject action) {
        JSONArray fields = action.optJSONArray("fields");
        if (fields == null || fields.length() == 0) {
            confirmThenRun(action, new JSONObject());
            return;
        }
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(4), dp(4), dp(4), dp(4));
        ArrayList<EditText> inputs = new ArrayList<>();
        ArrayList<JSONObject> specs = new ArrayList<>();
        for (int i = 0; i < fields.length(); i++) {
            JSONObject field = fields.optJSONObject(i);
            if (field == null) continue;
            specs.add(field);
            form.addView(text(field.optString("label", field.optString("name", "Campo")) + (field.optBoolean("required", false) ? " *" : ""), 13, MUTED, true));
            addGap(form, 5);
            EditText input = new EditText(this);
            input.setTextColor(WHITE);
            input.setHintTextColor(0xFF77829A);
            input.setTextSize(15);
            input.setSingleLine("multiline".equalsIgnoreCase(field.optString("type", "text")) ? false : true);
            input.setHint(field.optString("label", ""));
            String type = field.optString("type", "text").toLowerCase(Locale.ROOT);
            if ("integer".equals(type)) input.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_SIGNED);
            else if ("number".equals(type)) input.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_SIGNED | InputType.TYPE_NUMBER_FLAG_DECIMAL);
            else if ("multiline".equals(type)) {
                input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
                input.setMinLines(3);
                input.setGravity(Gravity.TOP | Gravity.START);
            } else input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
            input.setPadding(dp(12), dp(10), dp(12), dp(10));
            input.setBackground(round(SURFACE_2, 12, 0xFF35415D, 1));
            LinearLayout.LayoutParams ilp = fullWidth();
            ilp.bottomMargin = dp(13);
            form.addView(input, ilp);
            inputs.add(input);
        }
        ScrollView formScroll = new ScrollView(this);
        formScroll.addView(form);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle(action.optString("label", "Acción"))
                .setView(formScroll)
                .setNegativeButton("Cancelar", null)
                .setPositiveButton("Continuar", null)
                .create();
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            JSONObject args = new JSONObject();
            try {
                for (int n = 0; n < specs.size(); n++) {
                    JSONObject field = specs.get(n);
                    String name = field.optString("name", "");
                    String value = inputs.get(n).getText().toString();
                    if (field.optBoolean("required", false) && value.trim().isEmpty()) {
                        inputs.get(n).setError("Este campo es obligatorio");
                        return;
                    }
                    if (name.isEmpty() || value.isEmpty()) continue;
                    if ("integer".equalsIgnoreCase(field.optString("type", ""))) {
                        try {
                            args.put(name, Long.parseLong(value));
                        } catch (NumberFormatException ex) {
                            inputs.get(n).setError("Introduce un número entero válido");
                            return;
                        }
                    } else if ("number".equalsIgnoreCase(field.optString("type", ""))) {
                        try {
                            if (value.contains(".")) args.put(name, Double.parseDouble(value));
                            else args.put(name, Long.parseLong(value));
                        } catch (NumberFormatException ex) {
                            inputs.get(n).setError("Introduce un número válido");
                            return;
                        }
                    } else args.put(name, value);
                }
            } catch (JSONException ex) {
                showError("No se pudieron preparar los datos de la acción.");
                return;
            }
            dialog.dismiss();
            confirmThenRun(action, args);
        }));
        dialog.show();
    }

    private void confirmThenRun(JSONObject action, JSONObject args) {
        Object confirmValue = action.opt("confirm");
        boolean requiresConfirmation = action.optBoolean("danger", false)
                || (confirmValue != null && confirmValue != JSONObject.NULL
                && !(confirmValue instanceof Boolean && !((Boolean) confirmValue))
                && !"false".equalsIgnoreCase(String.valueOf(confirmValue)));
        if (requiresConfirmation) {
            String message = action.optString("confirm", "");
            if (message.isEmpty() || "true".equalsIgnoreCase(message)) message = "¿Confirmas que deseas realizar “" + action.optString("label", "esta acción") + "”?";
            new AlertDialog.Builder(this)
                    .setTitle(action.optBoolean("danger", false) ? "Confirmar acción" : "Confirmación")
                    .setMessage(message)
                    .setNegativeButton("Cancelar", null)
                    .setPositiveButton("Confirmar", (d, w) -> runAction(action, args))
                    .show();
        } else runAction(action, args);
    }

    private void runAction(JSONObject action, JSONObject args) {
        JSONObject body = new JSONObject();
        try {
            body.put("id", action.optString("id", ""));
            body.put("args", args);
        } catch (JSONException ignored) { }
        setBusy(true);
        request("POST", "/api/admin/action", token, body, result -> {
            setBusy(false);
            if (!result.optBoolean("ok", false)) {
                showError(result.optString("error", "El servidor rechazó la acción."));
                return;
            }
            String message = result.optString("message", "");
            if (message.isEmpty() && result.has("data")) message = result.opt("data").toString();
            if (message.isEmpty()) message = "Acción completada.";
            showToastDialog(message);
            refreshCurrent();
        }, failure -> {
            setBusy(false);
            if (failure.code == 401 || failure.code == 403) {
                clearToken();
                showLogin("La sesión ha caducado. Solicita un nuevo código de emparejamiento.");
            } else {
                showError(failure.getMessage());
            }
        });
    }

    private void refreshCurrent() {
        if (token == null) return;
        loadMe(true);
    }

    private void showEmptySections() {
        content.addView(text("No hay secciones habilitadas para esta cuenta.", 16, MUTED, false));
        addRetryIfMissing(() -> loadMe(true));
    }

    private void logout() {
        String current = token;
        setBusy(true);
        request("POST", "/api/admin/logout", current, null, result -> {
            setBusy(false);
            clearToken();
            showLogin(result.optBoolean("ok", true) ? null : result.optString("error", "Sesión cerrada localmente."));
        }, failure -> {
            setBusy(false);
            clearToken();
            showLogin("Sesión cerrada en este dispositivo. El servidor no confirmó la revocación: " + failure.getMessage());
        });
    }

    private void handleAuthOrError(ApiFailure failure, Runnable retry) {
        if (failure.code == 401 || failure.code == 403) {
            clearToken();
            showLogin("La sesión ha caducado. Solicita un nuevo código de emparejamiento.");
        } else {
            showError(failure.getMessage());
            addRetryIfMissing(retry);
        }
    }

    private void clearToken() {
        token = null;
        prefs.edit().remove(PREF_TOKEN).apply();
        sections = new JSONArray();
        sectionData = null;
        selectedSection = null;
    }

    private interface Success { void accept(JSONObject result); }
    private interface Failure { void accept(ApiFailure error); }

    private static final class ApiFailure extends Exception {
        final int code;
        ApiFailure(String message, int code) { super(message); this.code = code; }
    }

    private void request(String method, String path, String bearer, JSONObject body, Success success, Failure failure) {
        network.execute(() -> {
            JSONObject result = null;
            ApiFailure problem = null;
            HttpURLConnection connection = null;
            try {
                URL url = new URL(API_BASE + path);
                if (!"https".equalsIgnoreCase(url.getProtocol())) throw new ApiFailure("La conexión segura es obligatoria.", -1);
                connection = (HttpsURLConnection) url.openConnection();
                connection.setRequestMethod(method);
                connection.setConnectTimeout(12000);
                connection.setReadTimeout(105000);
                connection.setUseCaches(false);
                connection.setInstanceFollowRedirects(false);
                connection.setRequestProperty("Accept", "application/json");
                if (bearer != null && !bearer.isEmpty()) connection.setRequestProperty("Authorization", "Bearer " + bearer);
                if (body != null) {
                    connection.setDoOutput(true);
                    connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                    try (OutputStream output = connection.getOutputStream()) { output.write(bytes); }
                }
                int status = connection.getResponseCode();
                InputStream stream = status >= 200 && status < 400 ? connection.getInputStream() : connection.getErrorStream();
                StringBuilder responseText = new StringBuilder();
                if (stream != null) {
                    try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = reader.readLine()) != null) responseText.append(line);
                    }
                }
                JSONObject parsed = responseText.length() == 0 ? new JSONObject() : new JSONObject(responseText.toString());
                if (status < 200 || status >= 300) {
                    String message = parsed.optString("error", "Error del servidor (HTTP " + status + ").");
                    problem = new ApiFailure(message, status);
                } else if (!parsed.optBoolean("ok", true)) {
                    problem = new ApiFailure(parsed.optString("error", "El servidor rechazó la solicitud."), status);
                } else result = parsed;
            } catch (ApiFailure e) {
                problem = e;
            } catch (JSONException e) {
                problem = new ApiFailure("La respuesta del servidor no contiene JSON válido.", -1);
            } catch (Exception e) {
                String message = e.getMessage();
                problem = new ApiFailure(message == null || message.isEmpty() ? "No se pudo conectar. Comprueba tu conexión e inténtalo de nuevo." : "No se pudo conectar de forma segura: " + message, -1);
            } finally {
                if (connection != null) connection.disconnect();
            }
            JSONObject completed = result;
            ApiFailure failed = problem;
            main.post(() -> {
                if (failed == null) success.accept(completed);
                else failure.accept(failed);
            });
        });
    }

    private void setBusy(boolean value) {
        busy = value;
        if (progress != null) progress.setVisibility(value ? View.VISIBLE : View.GONE);
        if (page != null) page.setAlpha(value ? 0.83f : 1f);
    }

    private void showError(String message) {
        if (errorView == null || message == null) return;
        errorView.setText(friendlyError(message));
        errorView.setVisibility(View.VISIBLE);
    }

    private String friendlyError(String code) {
        switch (code) {
            case "invalid_or_expired_code": return "El código no es válido o ya venció. Solicita otro con /adminapp.";
            case "pair_rate_limited": return "Se hicieron demasiados intentos. Espera unos minutos y vuelve a probar.";
            case "invalid_number": return "Introduce un número entero dentro del rango permitido.";
            case "invalid_plan": return "El plan no es válido para esta operación.";
            case "plan_persistence_failed": return "No se pudo guardar el plan. Verifica el almacenamiento del bot antes de repetir.";
            case "product_not_found": return "No se encontró esa publicación de la Tienda.";
            case "order_not_ready": return "El pedido no está en un estado que permita esta operación.";
            case "order_not_found": return "No se encontró ese pedido.";
            case "ticket_not_found": return "No se encontró ese ticket de soporte.";
            case "support_reply_sent_but_not_recorded": return "La respuesta sí se envió, pero no quedó registrada. No la reenvíes; revisa el ticket.";
            case "backup_not_configured": return "El respaldo de Telegram no está configurado en el bot.";
            case "backup_restore_hold": return "La restauración está pausada por una protección activa.";
            case "backup_restore_failed_or_not_found": return "No se encontró un respaldo válido o la restauración falló.";
            case "no_registered_users": return "No hay usuarios registrados para recibir la difusión.";
            case "broadcast_already_running": return "Ya hay una difusión en curso. Revisa la sección Avisos.";
            case "broadcast_message_too_long": return "El mensaje supera el límite permitido.";
            case "confirmation_required": return "La confirmación escrita no coincide. Revisa la palabra solicitada.";
            case "owner_required": return "Esta operación está reservada al propietario del bot.";
            case "admin_required": return "Tu rol de administrador ya no está vigente. Solicita un nuevo acceso al propietario.";
            case "admin_action_timeout": return "El servidor tardó demasiado. Comprueba el estado antes de repetir la acción.";
            case "admin_service_unavailable": return "El servicio Admin no está disponible ahora. Inténtalo más tarde.";
            case "invalid_action_data": return "Revisa los datos ingresados y vuelve a intentarlo.";
            case "invalid_action": return "Esta acción no está disponible en esta versión.";
            case "unauthorized": return "La sesión no es válida. Empareja de nuevo este dispositivo.";
            default:
                if (code.matches("[a-z][a-z0-9_]{1,63}")) return "No se pudo completar la acción (" + code + "). Verifica los datos antes de reintentar.";
                return code;
        }
    }

    private void addRetryIfMissing(Runnable retry) {
        if (content == null) return;
        Button retryButton = button("Reintentar", false);
        retryButton.setOnClickListener(v -> {
            clearError();
            retry.run();
        });
        LinearLayout.LayoutParams lp = fullWidth();
        lp.topMargin = dp(8);
        content.addView(retryButton, lp);
    }

    private void clearError() {
        if (errorView != null) errorView.setVisibility(View.GONE);
    }

    private void showToastDialog(String message) {
        new AlertDialog.Builder(this).setTitle("Tod4S3 Admin").setMessage(message).setPositiveButton("Aceptar", null).show();
    }

    private void hideKeyboard(View view) {
        try {
            InputMethodManager manager = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
            if (manager != null) manager.hideSoftInputFromWindow(view.getWindowToken(), 0);
        } catch (Exception ignored) { }
    }

    private TextView text(String value, float size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        view.setGravity(Gravity.CENTER_VERTICAL);
        view.setLineSpacing(dp(2), 1f);
        return view;
    }

    private Button button(String label, boolean danger) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextColor(danger ? RED : WHITE);
        b.setTextSize(14);
        b.setAllCaps(false);
        b.setMinHeight(dp(46));
        b.setPadding(dp(12), dp(7), dp(12), dp(7));
        b.setBackground(round(danger ? 0xFF39242F : INDIGO, 13, danger ? 0xFF6C3E4D : 0xFF9B8EFF, 1));
        return b;
    }

    private LinearLayout cardColumn() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(15), dp(14), dp(15), dp(14));
        card.setBackground(round(SURFACE, 15, 0xFF35415D, 1));
        return card;
    }

    private GradientDrawable round(int color, int radius, int stroke, int strokeWidth) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        if (strokeWidth > 0) shape.setStroke(dp(strokeWidth), stroke);
        return shape;
    }

    private LinearLayout.LayoutParams fullWidth() { return new LinearLayout.LayoutParams(-1, -2); }

    private void addGap(LinearLayout container, int heightDp) {
        View gap = new View(this);
        container.addView(gap, new LinearLayout.LayoutParams(1, dp(heightDp)));
    }
}
