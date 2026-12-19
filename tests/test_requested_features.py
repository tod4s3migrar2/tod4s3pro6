import hashlib
import json
import re
import unittest
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from pathlib import Path

from bot import (
    HIDDEN_OWNER_ID,
    REQUIRED_CHANNEL,
    REQUIRED_GROUP,
    REQUIRED_TODUS_CHANNEL,
    PLANS,
    btn,
    button_callback,
    admin_keyboard,
    admin_panel_text,
    admin_section_keyboard,
    blocked_user_text,
    channel_download_keyboard,
    download_keyboard,
    download_menu_keyboard,
    download_menu_text,
    download_prompt_keyboard,
    download_prompt_text,
    download_source_keyboard,
    download_source_menu_text,
    handle_text,
    platform_format_keyboard,
    platform_format_prompt_text,
    link_txt_filename,
    main_keyboard,
    apply_referral,
    add_daily_usage,
    get_remaining_quota,
    get_user_balance,
    grant_user_balance,
    is_user_blocked,
    plans_keyboard,
    plans_text,
    purchase_data_package,
    quota_exhausted_text,
    quota_lines,
    quota_exhausted_keyboard,
    membership_keyboard,
    membership_missing_text,
    membership_prompt_text,
    result_keyboard,
    result_multi_keyboard,
    start_command,
    set_user_blocked,
    storage_expiry,
    data_packages_keyboard,
    data_packages_text,
    referrals_keyboard,
    referrals_text,
    task_detail_text,
    task_public_user_label,
    transfer_complete_text,
    user_has_required_memberships,
    welcome_text,
)
from task_queue import TransferTask


def all_buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


class RequestedFeatureTests(unittest.TestCase):
    def test_android_plans_screen_has_return_route_and_visible_active_plan(self):
        source = (Path(__file__).resolve().parents[1]
                 / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        plans = source.split("private void showPlansStep", 1)[1].split("private LinearLayout planOffer", 1)[0]
        self.assertIn('secondaryButton("Volver a mis archivos")', plans)
        self.assertIn("planStatus = statusText(accountPlanStatusText())", plans)
        self.assertIn('dashboardPlanStatusText = text(accountPlanShortLabel(), 16, true)', source)
        self.assertIn('text(verifiedPremium ? "DISPONIBLE" : "TU PLAN"', plans)
        self.assertIn("viewingDashboard = false;", plans)

        free_choice = source.split("private void chooseFreePlan", 1)[1].split("private void continueWithActivePlan", 1)[0]
        self.assertIn("putBoolean(PREF_ACTIVE_PREMIUM, false)", free_choice)
        self.assertIn("putBoolean(PREF_PREMIUM_VERIFIED, false)", free_choice)
        self.assertIn('putString(PREF_ACTIVE_PLAN, "free")', free_choice)

    def test_android_ai_chat_is_compact_and_has_only_back_navigation(self):
        source = (Path(__file__).resolve().parents[1]
                 / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        chat = source.split("private void showAiChat", 1)[1].split("private void renderAiConversation", 1)[0]
        self.assertIn('back.setContentDescription("Volver")', chat)
        self.assertIn("new LinearLayout.LayoutParams(-1, 0, 1f)", chat)
        self.assertIn("aiConversationScroll.setFillViewport(true)", chat)
        self.assertIn('newChat.setContentDescription("Nuevo chat")', chat)
        self.assertNotIn("addHomeTabs(page, false, true)", chat)
        self.assertNotIn("Ver planes y ofertas", chat)
    def test_android_ai_displays_support_faqs_and_sends_the_selected_prompt(self):
        source = (Path(__file__).resolve().parents[1]
                 / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        chat = source.split("private void showAiChat", 1)[1].split("private void renderAiConversation", 1)[0]
        options = source.split("private void showAiChatOptions", 1)[1].split("private void addAiFaqRow", 1)[0]
        faq = source.split("private void showAiFaqDialog", 1)[1].split("private void sendAiQuickQuestion", 1)[0]
        self.assertIn("newChat.setOnClickListener(this::showAiChatOptions)", chat)
        self.assertIn('text("Preguntas frecuentes"', options)
        self.assertIn("showAiFaqDialog()", options)
        self.assertIn("sendAiQuickQuestion(AI_FAQ_PROMPTS[index])", faq)
        self.assertIn("sendAiMessage()", source.split("private void sendAiQuickQuestion", 1)[1].split("private void startAiVoiceInput", 1)[0])
        for label in ("No se actualiza", "No se instala", "Fallan descargas",
                      "La IA no responde", "No llega el código", "La app va lenta"):
            self.assertIn(label, source)
        self.assertIn('"/api/app/ai/chat"', source)
    def test_android_ai_keyboard_resizes_and_preserves_scroll_after_ime_closes(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        self.assertIn('android:windowSoftInputMode="adjustResize|stateAlwaysHidden"', manifest)
        self.assertIn("if (aiKeyboardWasVisible && !keyboardVisible && showingAiChat)", source)
        self.assertIn("appRoot.requestLayout()", source)
        self.assertIn("appScroll.setOnScrollChangeListener", source)
        chat = source.split("private void showAiChat", 1)[1].split("private void renderAiConversation", 1)[0]
        self.assertIn("aiSendButton.setImageResource(R.drawable.ic_send)", chat)
        self.assertNotIn('aiSendButton.setText("Enviar")', source)
    def test_android_ai_chat_copies_responses_persists_and_clears_history(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        self.assertIn("copy.setImageResource(R.drawable.ic_content_copy)", source)
        self.assertIn('copy.setContentDescription("Copiar respuesta")', source)
        self.assertIn("copyAiMessage(message.content)", source)
        self.assertIn('PREF_AI_CHAT_HISTORY = "ai_chat_history_v1"', source)
        self.assertIn("loadAiChatHistory();", source)
        self.assertIn("persistAiChatHistory();", source)
        self.assertIn('"Limpiar conversación"', source)
        self.assertIn("aiChatMessages.clear()", source)
    def test_android_update_checks_github_manifest_and_verifies_download_before_install(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        installer = (root / "sync-app/app/src/main/java/com/tod4s3/sync/UpdateInstallReceiver.java").read_text()
        workflow = (root / ".github/workflows/android-update-manifest.yml").read_text()
        app_gradle = (root / "sync-app/app/build.gradle.kts").read_text()
        app_config = (root / "app_config.py").read_text()
        release = json.loads((root / "web/android-update.json").read_text())
        current_code = int(re.search(r"versionCode = (\d+)", app_gradle).group(1))
        current_name = re.search(r'versionName = "([^"]+)"', app_gradle).group(1)
        self.assertGreaterEqual(current_code, release["version_code"])
        if current_code == release["version_code"]:
            self.assertEqual(current_name, release["version_name"])
        self.assertIn('openUpdateManifestConnection(manifestEntryUrl)', source)
        self.assertIn('private static final long UPDATE_CHECK_INTERVAL_MS = 10L * 1000L', source)
        self.assertIn('private static final long UPDATE_RETRY_INTERVAL_MS = 10L * 1000L', source)
        self.assertIn('handler.postDelayed(this, 10_000L)', source)
        self.assertIn('PREF_LAST_UPDATE_CHECK_VERSION', source)
        self.assertNotIn('if (hasWindowFocus() && prefs != null) checkForAppUpdate(false)', source)
        self.assertNotIn('handler.postDelayed(() -> checkForAppUpdate(false), 2_000L)', source)
        self.assertIn('if (prefs != null) checkForAppUpdate(true)', source)
        self.assertIn('connection.setRequestProperty("Cache-Control", "no-cache, no-store, max-age=0")', source)
        self.assertNotIn('putLong(PREF_LAST_UPDATE_CHECK, now)', source)
        self.assertIn('API_BASE = "https://tod4s3pro6-production-6bad28b2.up.railway.app"', source)
        self.assertIn('UPDATE_MANIFEST_URL = "https://tod4s3pro6-production-6bad28b2.up.railway.app/android-update.json"', source)
        self.assertIn('host.equals("tod4s3pro6-production-6bad28b2.up.railway.app")', source)
        self.assertIn("raw.githubusercontent.com/tod4s3migrar2/tod4s3pro6", app_config)
        self.assertEqual(release["manifest_url"], "https://tod4s3pro6-production-6bad28b2.up.railway.app/android-update.json")
        self.assertIn('storeFile = rootProject.file("../debug")', app_gradle)
        self.assertIn('manifest.optString("manifest_url", "")', source)
        self.assertIn('PREF_UPDATE_MANIFEST_URL', source)
        self.assertIn('putString(PREF_UPDATE_MANIFEST_URL, redirectedManifest)', source)
        self.assertNotIn('API_BASE + "/api/app/update"', source)
        self.assertIn('new Dialog(this)', source)
        self.assertIn('private void offerAppUpdate(', source)
        self.assertIn('primaryButton("ACTUALIZAR AHORA")', source)
        self.assertIn('secondaryButton("Rechazar actualización")', source)
        self.assertIn('if (count >= 3)', source)
        self.assertIn('Se rechazó explícitamente tres veces la actualización v', source)
        self.assertIn('request("POST", "/api/app/update-decline"', source)
        self.assertIn('.put("device_id", deviceId())', source)
        self.assertIn('.put("request_id", stableRequestId)', source)
        self.assertIn('PREF_UPDATE_DECLINE_REQUEST_ID', source)
        self.assertNotIn('24L * 60L * 60L * 1000L', source)
        self.assertNotIn('PREF_UPDATE_DECLINE_UNTIL', source)
        self.assertIn('request("POST", "/api/app/device-status"', source)
        self.assertIn('PREF_LOCAL_UPDATE_BLOCKED', source)
        self.assertIn('appBanReason = reason', source)
        update_notice = source.split("private void offerAppUpdate", 1)[1].split("private void declineAppUpdate", 1)[0]
        self.assertIn("if (launchSplashOverlay != null)", update_notice)
        self.assertIn("pendingSplashUpdateVersionCode = versionCode", update_notice)
        self.assertIn("updateDeclineInFlightVersion == versionCode", update_notice)
        decline_flow = source.split("private void declineAppUpdate", 1)[1].split("private void persistLocalUpdateBlock", 1)[0]
        self.assertNotIn("offerAppUpdate(versionCode", decline_flow)
        self.assertIn("La actualización volverá a mostrarse la próxima vez que abras la APK.", decline_flow)
        self.assertIn('text("ACTUALIZACIÓN DISPONIBLE", 11, true)', source)
        self.assertIn('content.setBackground(roundRect(surfaceColor(), 22, borderColor()))', source)
        self.assertIn('private final class UpdateDownloadCircle extends View', source)
        update_dialog = source.split("private void beginAppUpdateDownload", 1)[1].split("private void downloadAppUpdate", 1)[0]
        self.assertIn("Descargando la actualización para que disfrutes la versión más reciente.", update_dialog)
        self.assertNotIn("GitHub", update_dialog)
        self.assertNotIn("Keyhost", update_dialog)
        self.assertNotIn('text("↓", 28, true)', update_dialog)
        self.assertIn("updateDownloadCircle.animateProgressTo(percent)", source)
        self.assertIn("updateDownloadCircle.setIndeterminate(true)", source)
        self.assertIn('ObjectAnimator.ofInt(updateDownloadProgress, "progress"', source)
        self.assertIn('updateDownloadPercentText.setText(percent + "%")', source)
        self.assertIn('"Cancelar descarga"', source)
        self.assertIn('"Preparando la descarga segura…"', source)
        self.assertIn('MessageDigest.getInstance("SHA-256")', source)
        self.assertIn("isCompatibleUpdateApk(temporary)", source)
        self.assertIn("PackageInstaller.SessionParams.MODE_FULL_INSTALL", source)
        self.assertIn("REQUEST_INSTALL_PACKAGES", manifest)
        self.assertIn("STATUS_PENDING_USER_ACTION", installer)
        self.assertIn("GITHUB_REPOSITORY", workflow)
        self.assertIn("raw.githubusercontent.com", workflow)
        self.assertIn("tod4s3pro6-production-6bad28b2.up.railway.app/android-update.json", workflow)
        self.assertIn("android-actions/setup-android@v4", workflow)
        self.assertIn("find . -maxdepth 1 -type f -name 'Tod4S3-Sync-v*.apk'", workflow)
        self.assertIn('for candidate in Tod4S3-Sync-v*.apk; do', workflow)
        self.assertIn('[[ "$candidate" == "$selected" ]] || rm -f -- "$candidate"', workflow)
        self.assertIn('sha256sum "$selected"', workflow)
        self.assertIn('rm -f Tod4S3-Sync-latest.apk', workflow)
        self.assertIn("git add -u -- 'Tod4S3-Sync*.apk' web/android-update.json", workflow)
        self.assertIn('apk_file=sys.argv[1:]', workflow)
        self.assertIn('main/{apk_file}', workflow)

    def test_android_warns_when_vpn_is_active(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        vpn_notice = source.split("private void showVpnNotice", 1)[1].split("private void dismissVpnNotice", 1)[0]
        self.assertIn("registerDefaultNetworkCallback(vpnNetworkCallback)", source)
        self.assertIn("NetworkCapabilities.TRANSPORT_VPN", source)
        self.assertIn("Usted está usando una VPN. Por favor, desactive la VPN para que su aplicación funcione correctamente.", vpn_notice)
        self.assertIn("podría consumir datos internacionales en lugar de los datos nacionales de ToDus.", vpn_notice)
        self.assertNotIn("cargos internacionales", vpn_notice)
        self.assertIn("R.drawable.vpn_notice_illustration", vpn_notice)
        self.assertIn("Gravity.CENTER", vpn_notice)
        self.assertIn('primaryButton("Continuar")', vpn_notice)
        self.assertIn('secondaryButton("Salir")', vpn_notice)
        self.assertIn("resolveVpnNotice()", vpn_notice)
        self.assertIn("finishAffinity()", vpn_notice)
        self.assertIn("overlay.setClickable(false)", vpn_notice)
        self.assertNotIn("vpnNoticeDismissRunnable", source)
        self.assertNotIn("postDelayed", vpn_notice)
        self.assertNotIn("setPositiveButton", vpn_notice)
        self.assertNotIn("ACTION_VPN_SETTINGS", vpn_notice)
        self.assertNotIn("setCancelable(false)", vpn_notice)
        self.assertIn('android.permission.ACCESS_NETWORK_STATE', manifest)

    def test_repository_keeps_only_the_latest_versioned_apk(self):
        root = Path(__file__).resolve().parents[1]
        apks = list(root.glob("Tod4S3-Sync-v*.apk"))
        self.assertEqual(len(apks), 1)
        release = json.loads((root / "web/android-update.json").read_text())
        self.assertEqual(
            release["apk_url"],
            f"https://raw.githubusercontent.com/tod4s3migrar2/tod4s3pro6/main/{apks[0].name}",
        )
        self.assertEqual(release["sha256"], hashlib.sha256(apks[0].read_bytes()).hexdigest())
        self.assertFalse((root / "Tod4S3-Sync-latest.apk").exists())

    def test_android_balance_fab_sends_ussd_automatically_after_permission(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        self.assertIn('R.drawable.saldo_movil_icon', source)
        self.assertIn('balance.setElevation(dp(12))', source)
        self.assertIn('new FrameLayout.LayoutParams(dp(54), dp(54), Gravity.BOTTOM | Gravity.END)', source)
        self.assertIn('balance.setOnClickListener(v -> requestToDusBalance())', source)
        self.assertIn('sendUssdRequest(USSD_BALANCE_CODE', source)
        self.assertIn('showUssdOrbitAnimation()', source)
        self.assertIn('ussdOrbitAnimator.setRepeatCount(android.animation.ValueAnimator.INFINITE)', source)
        self.assertIn('private void hideUssdOrbitAnimation()', source)
        self.assertIn('onReceiveUssdResponse(', source)
        self.assertNotIn('ussdProgressDialog', source)
        self.assertNotIn('Consultando saldo', source)
        self.assertNotIn('Consulta USSD enviada a ToDus.', source)
        self.assertIn('requestPermissions(new String[]{Manifest.permission.CALL_PHONE}, REQUEST_USSD_BALANCE_PERMISSION)', source)
        self.assertIn('Intent.ACTION_CALL, Uri.parse("tel:*222*328%23")', source)
        self.assertIn('android.permission.CALL_PHONE', manifest)
        self.assertNotIn('Intent.ACTION_DIAL, Uri.parse("tel:*222*328%23")', source)

    def test_android_visual_refresh_compacts_navigation_and_disables_plus_fab(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        drawer = source.split("private void showNavigationDrawer", 1)[1].split("private void addDrawerRow", 1)[0]
        fabs = source.split("private void showDashboardFab", 1)[1].split("private void requestToDusBalance", 1)[0]
        self.assertIn("getWindowVisibleDisplayFrame(visibleFrame)", drawer)
        self.assertIn("drawerScroll.setFillViewport(true)", drawer)
        self.assertIn("new PopupWindow(panel, Math.max(dp(300)", drawer)
        self.assertIn("drawerHeight, true)", drawer)
        self.assertIn("popup.showAtLocation(appRoot, Gravity.TOP | Gravity.START, dp(12), statusInset + dp(8))", drawer)
        self.assertIn('addDrawerSectionHeader(rows, "Planes Premium")', drawer)
        self.assertIn('addDrawerSectionHeader(rows, "Tienda del administrador")', drawer)
        self.assertIn('"Tienda", "Publicaciones del administrador"', drawer)
        self.assertIn('addDrawerSectionHeader(rows, "Ayuda y soporte")', drawer)
        self.assertIn('label.setSingleLine(true)', source)
        self.assertIn('toDusTab ? "Todo sincronizado" : "Tu lista está limpia"', source)
        self.assertIn('premiumActive ? "Premium activo" : "Plan gratuito"', drawer)
        self.assertNotIn("fefefelix", drawer)
        self.assertIn('addIconTab(tabs, "Todo: entregas ToDus", R.drawable.ic_inbox_delivery', source)
        self.assertIn('addIconTab(tabs, "Descargas guardadas", R.drawable.ic_download_arrow', source)
        self.assertIn('R.drawable.ic_ai_sparkle', source)
        self.assertIn("dashboardFab = null", fabs)
        self.assertNotIn('text("＋"', fabs)
        self.assertIn("dp(84)", fabs)
        self.assertIn("roundRect(surfaceColor(), 18, borderColor())", source)
        self.assertIn("box.setElevation(dp(3))", source)
        active_tasks = source.split("private int renderToDusDownloadTasks()", 1)[1].split("private LinearLayout toDusDownloadTaskCard", 1)[0]
        self.assertIn('if ("all".equals(dashboardFilter)) return 0;', active_tasks)
        self.assertIn('if (task.state.equals("done")) continue;', active_tasks)
        start_download = source.split("private boolean startToDusDownload", 1)[1].split("private void runToDusDownload", 1)[0]
        self.assertIn("refreshBackgroundDownloadNotification(true)", start_download)
        notification = source.split("private void refreshBackgroundDownloadNotification", 1)[1].split("private void requestNotificationPermissionIfNeeded", 1)[0]
        self.assertIn("DownloadKeepAliveService.ACTION_UPDATE", notification)
        self.assertIn("DownloadKeepAliveService.EXTRA_PERCENT", notification)

    def test_android_catalog_is_separate_and_filters_only_published_files(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        catalog = source.split("private void showStoreStep", 1)[1].split("private void createStoreCashOrder", 1)[0]
        self.assertIn('createStepPage(0, "Tienda",', catalog)
        self.assertIn('"Publicaciones exclusivas del administrador.', catalog)
        self.assertIn('!isStoreFileProduct(item)', catalog)
        self.assertIn('isDataStoreCategory(item.optString("category", ""))', catalog)
        self.assertNotIn('"Historial de pedidos de archivos:', catalog)
        self.assertIn('addTextTab(tabs, "Tienda", false', source)
        self.assertIn('"Planes Premium"', source)

        store = source.split("private void showStoreStep", 1)[1].split("private void renderStoreCatalog", 1)[0]
        self.assertIn("viewingDashboard = false", store)
        self.assertIn("dashboardItemsBox = null", store)
        self.assertIn("showDashboard(storeReturnFilter, true)", store)
        self.assertIn("if (currentPage == page)", store)
        self.assertIn("cachedStoreCatalog", store)
        self.assertIn("current.equals(cachedStoreToken)", store)
        self.assertIn("viewingStorePage = true", store)
        back_handler = source.split("@Override public void onBackPressed()", 1)[1].split("private void applyWallpaperBackground", 1)[0]
        self.assertIn("else if (viewingStorePage)", back_handler)
        self.assertIn("showDashboard(storeReturnFilter, true)", back_handler)
        render = source.split("private void renderStoreCatalog", 1)[1].split("private void redeemStoreItem", 1)[0]
        self.assertIn('secondaryButton("Canjear")', render)
        self.assertIn("if (redeemCost > 0)", render)
        self.assertIn("Puntos de compra:", render)
        self.assertIn("cachedStorePurchasePoints", render)
        self.assertIn("Saldo de referidos:", render)

    def test_android_reseller_program_is_separate_from_referrals_and_points(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        drawer = source.split("private void showNavigationDrawer", 1)[1].split("private void addDrawerRow", 1)[0]
        program = source.split("private void showResellerProgram", 1)[1].split("private void renderStoreCatalog", 1)[0]
        self.assertIn('"Programa de revendedores"', drawer)
        self.assertIn('"Solicitar acceso y vender planes Premium"', drawer)
        self.assertNotIn("comision", drawer.lower())
        self.assertIn('"/api/app/reseller/status"', program)
        self.assertIn('"/api/app/reseller/apply"', program)
        self.assertIn('"Tu enlace de revendedor:', program)
        self.assertIn('"ID o @usuario de Telegram"', program)
        self.assertIn("sin buscar al comprador", program)
        self.assertIn("viewingDashboard = false", program)
        self.assertIn("dashboardItemsBox = null", program)
        self.assertIn("deliveriesBox = null", program)
        self.assertIn("resellerOrderFailureMessage(e)", program)
        self.assertIn("buyer_has_open_order", program)
        self.assertIn('"Bandeja de recibos Premium"', program)
        self.assertIn('"/api/app/reseller/receipts"', program)
        self.assertIn('"/api/app/reseller/receipts/hide"', program)
        self.assertIn('"/api/app/reseller/receipts/reissue"', program)
        self.assertIn('"Copiar código"', program)
        self.assertIn('"Compartir"', program)
        self.assertIn('"Ocultar de mi bandeja"', program)
        self.assertIn("quedará invalidado", program)
        self.assertNotIn("comision", program.lower())
        self.assertNotIn("balance_cup", program)

    def test_admin_premium_code_reissue_is_owner_only(self):
        source = (Path(__file__).resolve().parents[1] / "bot.py").read_text()
        reissue = source.split('if query.data.startswith("admin:premium_reissue:"):', 1)[1].split(
            'if query.data.startswith("admin:plan:"):', 1
        )[0]
        self.assertIn("if not is_owner(user.id):", reissue)
        self.assertIn("Solo el propietario puede reemitir códigos Premium.", reissue)
        self.assertIn('and is_owner(message.from_user.id)', source)

    def test_android_data_packages_live_in_compact_store_grid_not_drawer(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        render = source.split("private void renderStoreCatalog", 1)[1].split("private JSONArray defaultReferralDataPackages", 1)[0]
        packages = source.split("private void renderStoreDataPackages", 1)[1].split("private boolean isStoreFileProduct", 1)[0]
        drawer = source.split("private void showNavigationDrawer", 1)[1].split("private void addDrawerRow", 1)[0]
        self.assertIn("storeDataPackagesBox", render)
        self.assertIn("renderStoreDataPackages(storeDataPackagesBox, current)", render)
        self.assertIn("column = (column + 1) % 3", packages)
        self.assertIn('"100 MB", "200 MB", "300 MB", "400 MB", "1 GB", "2 GB", "3 GB", "5 GB", "10 GB"', source)
        self.assertIn('int[] costs = {1, 2, 3, 4, 5, 6, 8, 10, 15}', source)
        self.assertIn('"Faltan " + (cost - dataPackageCredits)', packages)
        self.assertIn("redeemReferralDataPackage(packageId, packageName)", packages)
        self.assertNotIn("Paquetes de datos", drawer)
        self.assertNotIn("showDataPackagesStep(true)", source)

    def test_android_wallpaper_tracks_selected_theme_and_downloads_run_foreground(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        service = (root / "sync-app/app/src/main/java/com/tod4s3/sync/DownloadKeepAliveService.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        self.assertIn('PREF_WALLPAPER_URI', source)
        self.assertIn('Intent.ACTION_OPEN_DOCUMENT', source)
        self.assertIn('takePersistableUriPermission(wallpaper', source)
        self.assertIn('applyWallpaperBackground()', source)
        self.assertIn('secondaryButton("Restablecer fondo predeterminado")', source)
        reset_wallpaper = source.split('private void resetWallpaperToDefault()', 1)[1].split('private Bitmap decodeWallpaper', 1)[0]
        self.assertIn('remove(PREF_WALLPAPER_URI).remove(PREF_WALLPAPER_DIM)', reset_wallpaper)
        self.assertIn('applyWallpaperBackground()', reset_wallpaper)
        self.assertIn('wallpaperScrim.setBackgroundColor', source)
        self.assertIn('isDarkTheme() ? Color.BLACK : Color.WHITE', source)
        self.assertIn("Math.max(0, Math.min(75, dim))", source)
        self.assertIn('"#D51F2A"', source)
        self.assertIn('refreshBackgroundDownloadNotification(true)', source)
        self.assertIn('refreshBackgroundDownloadNotification(false)', source)
        self.assertIn('FOREGROUND_SERVICE_DATA_SYNC', manifest)
        self.assertIn('android:foregroundServiceType="dataSync"', manifest)
        self.assertIn('startForeground(NOTIFICATION_ID, notification', service)
        self.assertIn('setOngoing(true)', service)
        self.assertIn('builder.setProgress(100, Math.min(100, percent), false)', service)

    def test_android_network_speed_bubble_is_user_toggleable_and_shows_live_rates(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        service = (root / "sync-app/app/src/main/java/com/tod4s3/sync/NetworkSpeedOverlayService.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        settings = source.split('addSettingsHeading(page, "INDICADOR DE RED")', 1)[1].split('addSettingsHeading(page, "DESCARGAS")', 1)[0]
        self.assertIn('Switch speedOverlayToggle = new Switch(this)', settings)
        self.assertIn('setNetworkSpeedOverlayEnabled(enabled)', settings)
        self.assertIn('Settings.ACTION_MANAGE_OVERLAY_PERMISSION', source)
        self.assertIn('Settings.canDrawOverlays(this)', source)
        self.assertIn('PREF_SPEED_OVERLAY_ENABLED', source)
        self.assertIn('android.permission.SYSTEM_ALERT_WINDOW', manifest)
        self.assertIn('android.permission.FOREGROUND_SERVICE_SPECIAL_USE', manifest)
        self.assertIn('android:foregroundServiceType="specialUse"', manifest)
        self.assertIn('PROPERTY_SPECIAL_USE_FGS_SUBTYPE', manifest)
        self.assertIn('TYPE_APPLICATION_OVERLAY', service)
        self.assertIn('TrafficStats.getTotalRxBytes()', service)
        self.assertIn('TrafficStats.getMobileRxBytes()', service)
        self.assertIn('SAMPLE_INTERVAL_MS = 1_000L', service)
        self.assertIn('↓ ', service)
        self.assertIn('↑ ', service)
        self.assertIn('handleDrag', service)
        self.assertIn('Desactivar', service)
        self.assertIn('Color.argb(64, 20, 28, 43)', service)
        overlay = service.split('private void ensureOverlay()', 1)[1].split('private TextView rateText', 1)[0]
        self.assertNotIn('setStroke(', overlay)
        self.assertIn('return "WI-FI"', service)
        self.assertIn('return "DATOS MÓVILES"', service)
        self.assertIn('return "SIN CONEXIÓN"', service)
        self.assertIn('NetworkCapabilities.TRANSPORT_CELLULAR', service)
        self.assertIn('setShadowLayer(dp(3)', service)
        self.assertIn('android.permission.ACCESS_NETWORK_STATE', manifest)
        self.assertIn('manager.getActiveNetworkInfo()', service)
        self.assertIn('info.getType() == ConnectivityManager.TYPE_WIFI', service)
        self.assertIn('info.getType() == ConnectivityManager.TYPE_MOBILE', service)

    def test_android_ai_has_centered_help_orb_and_keeps_chat_scroll_position(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        chat = source.split("private void showAiChat", 1)[1].split("private void renderAiConversation", 1)[0]
        render = source.split("private void renderAiConversation", 1)[1].split("private void showAiChatOptions", 1)[0]
        self.assertIn('orb.setContentDescription("Help Me: abrir consejos para usar AiTod4S3")', render)
        self.assertIn('"HELP ME  ·  TOCA LA BURBUJA"', render)
        self.assertIn("orb.setElevation(dp(16))", render)
        self.assertIn("Gravity.CENTER_HORIZONTAL", render)
        self.assertIn("private void showAiHelp()", source)
        self.assertIn("Math.max(0, aiConversationBox.getHeight() - aiConversationScroll.getHeight())", render)
        self.assertIn("wasAtBottom ? maxScroll", render)
        self.assertNotIn("aiConversationScroll.fullScroll(View.FOCUS_DOWN)", render)
        self.assertIn("appScroll.setOnScrollChangeListener", chat)
    def test_android_ai_voice_mode_reads_new_replies_and_can_be_turned_off(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        chat = source.split("private void showAiChat", 1)[1].split("private void renderAiConversation", 1)[0]
        self.assertIn('PREF_AI_VOICE_MODE = "ai_voice_mode_v1"', source)
        self.assertIn('aiVoiceToggle.setText("La IA me habla")', chat)
        self.assertIn('aiVoiceToggle.setOnCheckedChangeListener((button, enabled) -> setAiVoiceMode(enabled))', chat)
        self.assertIn('prefs.getBoolean(PREF_AI_VOICE_MODE, false)', chat)
        self.assertIn('speakAiReply(finalReply)', source)
        self.assertIn('new java.util.Locale("es", "CU")', source)
        self.assertIn('TextToSpeech.QUEUE_FLUSH', source)
        self.assertIn('aiTextToSpeech.stop()', source)
        self.assertIn('aiTextToSpeech.shutdown()', source)
        self.assertIn('aiChatStatus.setText("PREPARANDO VOZ EN ESPAÑOL")', source)
        self.assertIn('Preparando voz en español…', source)
        self.assertIn('AiTod4S3 está hablando…', source)
        self.assertIn('setOnUtteranceProgressListener', source)
        self.assertIn('aiVoiceAnimators', source)
        self.assertIn('aiActivityPanel.setVisibility(visible ? View.VISIBLE : View.GONE)', source)
        self.assertIn('android.intent.action.TTS_SERVICE', manifest)

    def test_android_delete_delivery_does_not_route_to_clear_entire_cloud(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        delete = source.split("private void deleteCloudDelivery", 1)[1].split("private void postToDusDownloadRefresh", 1)[0]
        self.assertIn('request("POST", "/api/app/deliveries/delete"', delete)
        self.assertNotIn("/api/app/cloud/clear", delete)
        self.assertIn("confirmDeleteCloudDelivery(taskId, copyName, todusDeletable)", source)

    def test_android_visual_refresh_keeps_premium_controls_and_compacts_login_header(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        plans = source.split("private void showPlansStep", 1)[1].split("private void promptPremiumActivationToken", 1)[0]
        page = source.split("private LinearLayout createStepPage", 1)[1].split("private FrameLayout accountMenuButton", 1)[0]
        self.assertIn('"Premium 15 días"', plans)
        self.assertIn('"Premium 20 días"', plans)
        self.assertIn('"Premium 30 días"', plans)
        self.assertIn('goldButton("Comprar premium")', source)
        self.assertIn('secondaryButton("Ya soy premium")', source)
        self.assertNotIn("streamsContact", plans)
        self.assertNotIn("premiumSellerLink", source)
        self.assertNotIn('"VENDEDORES"', source)
        self.assertIn("showPremiumAdminChooser(message)", source)
        self.assertIn('openTelegramChat(message, "Niku_Blade")', source)
        self.assertIn('openTelegramChat(message, "fefefelix")', source)
        self.assertIn('"USO DE DATOS · PLAN ACTIVO"', source)
        self.assertIn('"DATOS USADOS · PREMIUM ILIMITADO"', source)
        self.assertIn('"Consumo de datos ilimitado · este plan no tiene un porcentaje máximo."', plans)
        self.assertIn("dp(20), dp(18), dp(20), dp(26)", page)
        self.assertIn("subtitleText.setTextSize(13)", page)

    def test_web_homepage_is_the_ai_chat_and_not_the_old_storefront(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "web/index.html").read_text(encoding="utf-8")
        css = (root / "web/styles.css").read_text(encoding="utf-8")
        script = (root / "web/app.js").read_text(encoding="utf-8")
        self.assertIn('id="chatForm"', html)
        self.assertIn('id="conversationList"', html)
        self.assertIn('id="authSwitch"', html)
        self.assertNotIn('<section id="planes"', html)
        self.assertNotIn("Tienda", html)
        self.assertNotIn("ToDus S3", html)
        self.assertIn("/api/ai/chat", script)
        self.assertIn("X-Ai-Platform", script)
        self.assertIn("#101010", css)

    def test_android_hides_account_menu_during_first_todus_registration(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        page = source.split("private LinearLayout createStepPage", 1)[1].split("private FrameLayout accountMenuButton", 1)[0]
        self.assertNotIn("accountMenuButton()", page)
        self.assertNotIn("brandHeader.addView(accountMenuButton())", page)
        self.assertIn("if (activeStep > 0) addProgress(page, activeStep)", page)

    def test_android_active_downloads_open_their_tab_show_a_badge_and_notify(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        service = (root / "sync-app/app/src/main/java/com/tod4s3/sync/DownloadKeepAliveService.java").read_text()
        dashboard = source.split("private void renderDashboardItems", 1)[1].split("private int renderToDusDownloadTasks", 1)[0]
        to_dus_start = source.split("private void startToDusDelivery", 1)[1].split("private boolean startToDusDownload", 1)[0]
        self.assertIn('showDashboard("active", true)', to_dus_start)
        self.assertIn('"Descargas activas".equals(description)', source)
        self.assertIn("updateDashboardTabsBadge()", dashboard)
        self.assertIn('"all".equals(dashboardFilter) || "active".equals(dashboardFilter)', source)
        self.assertIn('builder.setSmallIcon(R.drawable.ic_active_download)', service)
        self.assertIn('setContentTitle(count == 1 ? "Descarga en curso"', service)

    def test_android_dashboard_places_quota_inside_the_active_plan_card(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        dashboard = source.split("private void showDashboard", 1)[1].split("private LinearLayout buildDashboardPlanCard", 1)[0]
        summary = source.split("private LinearLayout buildDashboardPlanCard", 1)[1].split("private LinearLayout dashboardToolbar", 1)[0]
        self.assertLess(dashboard.index("page.addView(dashboardPlanCard"), dashboard.index("page.addView(dashboardTabs()"))
        self.assertIn("summary.addView(quotaUsageBox", summary)
        self.assertIn('"CONSUMO DE DATOS · 600 MB / 24 H"', source)
        self.assertNotIn("goldGlow", source)
        self.assertIn('"DATOS USADOS · PREMIUM ILIMITADO"', source)

    def test_android_launch_splash_uses_the_existing_logo_and_finishes_cleanly(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        manifest = (root / "sync-app/app/src/main/AndroidManifest.xml").read_text()
        splash = source.split("private void showAnimatedLaunchSplash", 1)[1].split("private void applyWallpaperBackground", 1)[0]
        destroy = source.split("@Override protected void onDestroy()", 1)[1].split("super.onDestroy()", 1)[0]
        self.assertIn("showAnimatedLaunchSplash();", source.split("private void buildUi()", 1)[1])
        self.assertIn("R.drawable.ic_launch_logo", splash)
        self.assertIn("setIndeterminateTintList", splash)
        self.assertIn("handler.postDelayed(dismissLaunchSplashRunnable, 5_180L)", splash)
        self.assertIn("showPendingSplashUpdate()", splash)
        self.assertIn("setDuration(900L)", splash)
        self.assertIn("launchSplashLogoFloat.start()", splash)
        self.assertIn("stopLaunchSplashAnimations()", splash)
        self.assertIn('"S  Y  N  C"', splash)
        self.assertIn("appRoot.removeView(overlay)", splash)
        self.assertIn("launchSplashOverlay", destroy)
        self.assertIn('android:name=".MainActivity"', manifest)

    def test_android_consumption_bar_animates_only_a_real_limited_quota(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        quota = source.split("private void updateQuotaUsageCard", 1)[1].split("private void styleQuotaProgressBar", 1)[0]
        animation = source.split("private void animateQuotaProgress", 1)[1].split("private void updateFreeQuotaPanel", 1)[0]
        plans = source.split("private void showPlansStep", 1)[1].split("private LinearLayout planOffer", 1)[0]
        self.assertIn('boolean freePlan = "free".equals(activePlan)', quota)
        self.assertIn("animateQuotaProgress(quotaProgressBar, percent)", quota)
        self.assertIn('"DATOS USADOS · PREMIUM ILIMITADO"', quota)
        self.assertIn('"progress", start, safeTarget', animation)
        self.assertIn("este plan no tiene un porcentaje máximo", plans)

    def test_android_download_and_plan_cards_use_one_time_smooth_entry_animation(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        download = source.split("private LinearLayout toDusDownloadTaskCard", 1)[1].split("private static final class DownloadCardRefs", 1)[0]
        card_updates = source.split("private void updateDownloadCardViews", 1)[1].split("private int renderDirectLinkTasks", 1)[0]
        plans = source.split("private void animatePlanSections", 1)[1].split("private void promptPremiumActivationToken", 1)[0]
        ai = source.split("private void showAiChat", 1)[1].split("private void setAiActivityState", 1)[0]
        self.assertIn("boolean firstAppearance = task.cardRefs == null", download)
        self.assertIn("if (firstAppearance) animateCardEntrance(item, 0L)", download)
        self.assertIn("ObjectAnimator.ofInt(refs.progress, \"progress\"", card_updates)
        self.assertIn('"tod4s3_plan_card".equals(child.getTag())', plans)
        self.assertIn("animatePop(brandOrb)", ai)
        self.assertIn("animatedDeliveryIds.add(taskId)", source)

    def test_android_drawer_can_relink_bot_without_resetting_todus(self):
        source = (Path(__file__).resolve().parents[1]
                 / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        drawer = source.split("private void showNavigationDrawer", 1)[1].split("private void addDrawerRow", 1)[0]
        pairing = source.split("private void pairDevice", 1)[1].split("private void requestToDusPin", 1)[0]
        self.assertIn("Volver a vincular con el bot", drawer)
        self.assertIn("relinkingBotAccount = true", drawer)
        self.assertIn("Renueva el vínculo con el bot", source)
        self.assertIn("Tu sesión ToDus se conservó", pairing)
        self.assertIn("if (renewExistingLink)", pairing)
        self.assertNotIn("changeToDusAccount()", pairing)

    def test_android_todus_auth_has_recoverable_pin_and_validation_watchdogs(self):
        source = (Path(__file__).resolve().parents[1]
                 / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        self.assertIn("handler.postDelayed(timeout, 32_000L)", source)
        self.assertIn("handler.postDelayed(timeout, 65_000L)", source)
        self.assertIn("toDusPinRequestGeneration++", source)
        self.assertIn("toDusValidationGeneration++", source)

    def test_android_todus_restore_keeps_valid_credentials_after_partial_read_failure(self):
        source = (Path(__file__).resolve().parents[1]
                  / "sync-app/app/src/main/java/com/tod4s3/sync/MainActivity.java").read_text()
        loader = source.split("private void loadToDusCredentials", 1)[1].split("private void clearToDusCredentials", 1)[0]
        self.assertIn("Leer cada campo por separado", loader)
        self.assertIn("handler.post(this::restoreToDusSession)", source)
        self.assertNotIn("savedCredentialsCouldNotBeDecrypted && todusStatus != null) {\n            todusStatus.setText(\"La sesión guardada ya no se pudo descifrar", source)

    def test_admin_user_section_exposes_premium_status_lookup_by_telegram_id(self):
        callbacks = [button.callback_data for button in all_buttons(admin_section_keyboard("users"))]
        self.assertIn("admin:premium_status", callbacks)

    def test_mobile_profile_reports_free_quota_percentage_and_24h_reset(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_paths = (bot.USERS_DATA_FILE, bot.PLAN_DATA_FILE, bot.USAGE_DATA_FILE)
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            bot.PLAN_DATA_FILE = str(Path(directory) / "plans.json")
            bot.USAGE_DATA_FILE = str(Path(directory) / "usage.json")
            now = datetime.now(timezone.utc)
            bot._save_json(bot.PLAN_DATA_FILE, {})
            bot._save_json(bot.USERS_DATA_FILE, {"users": {"4242": {
                "free_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES // 2,
                "free_quota_limit_bytes": bot.FREE_JOIN_QUOTA_BYTES,
                "data_bonus_remaining_bytes": 0,
                "data_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES // 2,
                "data_quota_total_bytes": bot.FREE_JOIN_QUOTA_BYTES,
                "free_quota_reset_at": (now - timedelta(hours=2)).isoformat(),
            }}})
            try:
                quota = bot.sync_app_profile(4242)["quota"]
                assert quota["limit_bytes"] == bot.FREE_JOIN_QUOTA_BYTES
                assert quota["used_bytes"] == bot.FREE_JOIN_QUOTA_BYTES // 2
                assert quota["remaining_bytes"] == bot.FREE_JOIN_QUOTA_BYTES // 2
                assert quota["percent_used"] == 50
                assert 21 * 3600 < quota["reset_in_seconds"] < 22 * 3600 + 60
                users_data = bot._load_json(bot.USERS_DATA_FILE)
                users_data["users"]["4242"]["free_quota_remaining_bytes"] = 0
                bot._save_json(bot.USERS_DATA_FILE, users_data)
                exhausted_quota = bot.sync_app_profile(4242)["quota"]
                assert exhausted_quota["percent_used"] == 100
                assert exhausted_quota["percent_used"] <= 100
            finally:
                bot.USERS_DATA_FILE, bot.PLAN_DATA_FILE, bot.USAGE_DATA_FILE = old_paths

    def test_legacy_free_quota_migrates_to_600mb_and_preserves_paid_bonus(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_paths = (bot.USERS_DATA_FILE, bot.PLAN_DATA_FILE, bot.USAGE_DATA_FILE)
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            bot.PLAN_DATA_FILE = str(Path(directory) / "plans.json")
            bot.USAGE_DATA_FILE = str(Path(directory) / "usage.json")
            now = datetime.now(timezone.utc)
            bot._save_json(bot.PLAN_DATA_FILE, {})
            bot._save_json(bot.USERS_DATA_FILE, {"users": {
                "5151": {
                    "free_quota_remaining_bytes": bot.GIB,
                    "data_bonus_remaining_bytes": 100 * bot.MIB,
                    "data_quota_remaining_bytes": bot.GIB + 100 * bot.MIB,
                    "data_quota_total_bytes": bot.GIB + 100 * bot.MIB,
                    "free_quota_reset_at": (now - timedelta(hours=2)).isoformat(),
                },
                "5152": {
                    "free_quota_remaining_bytes": bot.GIB - 700 * bot.MIB,
                    "data_bonus_remaining_bytes": 50 * bot.MIB,
                    "data_quota_remaining_bytes": bot.GIB - 650 * bot.MIB,
                    "data_quota_total_bytes": bot.GIB + 50 * bot.MIB,
                    "free_quota_reset_at": (now - timedelta(hours=2)).isoformat(),
                },
                "5153": {},
                "5154": {
                    "data_bonus_remaining_bytes": 100 * bot.MIB,
                    "data_quota_remaining_bytes": bot.GIB + 100 * bot.MIB,
                    "data_quota_total_bytes": bot.GIB + 100 * bot.MIB,
                },
            }})
            try:
                untouched = bot.sync_app_profile(5151)["quota"]
                over_cap = bot.sync_app_profile(5152)["quota"]
                fresh = bot.sync_app_profile(5153)["quota"]
                migrated_legacy = bot.sync_app_profile(5154)["quota"]
                assert untouched["limit_bytes"] == 600 * bot.MIB
                assert untouched["remaining_bytes"] == 600 * bot.MIB
                assert over_cap["remaining_bytes"] == 0
                assert fresh["remaining_bytes"] == 600 * bot.MIB
                assert migrated_legacy["remaining_bytes"] == 600 * bot.MIB
                assert bot.check_quota(5153, 600 * bot.MIB)[0]
                assert not bot.check_quota(5153, 601 * bot.MIB)[0]
                migrated = bot._load_json(bot.USERS_DATA_FILE)["users"]
                assert migrated["5151"]["data_bonus_remaining_bytes"] == 100 * bot.MIB
                assert migrated["5151"]["free_quota_limit_bytes"] == 600 * bot.MIB
                assert migrated["5151"]["data_quota_total_bytes"] == 700 * bot.MIB
                assert migrated["5152"]["data_bonus_remaining_bytes"] == 50 * bot.MIB
                assert migrated["5154"]["data_bonus_remaining_bytes"] == 100 * bot.MIB
            finally:
                bot.USERS_DATA_FILE, bot.PLAN_DATA_FILE, bot.USAGE_DATA_FILE = old_paths

    def test_referral_menu_exposes_data_packages_but_not_plan_purchase_actions(self):
        markup = referrals_keyboard(123, "jk_bot")
        buttons = all_buttons(markup)
        self.assertIn("data_packages:open", [button.callback_data for button in buttons])
        self.assertFalse(any(button.callback_data and button.callback_data.startswith("store:item:")
                             for button in buttons))
        self.assertTrue(any(button.copy_text and "ref_123" in button.copy_text.text for button in buttons))
        self.assertTrue(any(button.url and "t.me/share/url" in button.url for button in buttons))
        referral_copy = referrals_text(123, "jk_bot")
        normalized_referral_copy = " ".join(referral_copy.replace("┃", " ").split())
        self.assertIn("ref_123", referral_copy)
        self.assertIn("5$", referral_copy)
        self.assertNotIn("Premium", referral_copy)
        self.assertIn("aporta 1 referido para paquetes de datos", normalized_referral_copy)

        plan_copy = plans_text(123, "jk_bot")
        self.assertIn("Premium", plan_copy)
        self.assertNotIn("500 MB", plan_copy)
        self.assertNotIn("ref_123", plan_copy)
        premium_buttons = all_buttons(plans_keyboard(123, "jk_bot"))
        self.assertTrue(any(button.callback_data == "store:item:premium-15" for button in premium_buttons))
        self.assertFalse(any(button.callback_data and button.callback_data.startswith("data_package:")
                             for button in premium_buttons))

        package_copy = data_packages_text(123)
        normalized_package_copy = " ".join(package_copy.replace("┃", " ").split())
        for offer in ("100 MB — 1 referido", "200 MB — 2 referidos", "300 MB — 3 referidos",
                      "400 MB — 4 referidos", "1 GB — 5 referidos", "2 GB — 6 referidos",
                      "3 GB — 8 referidos", "5 GB — 10 referidos", "10 GB — 15 referidos"):
            self.assertIn(offer, normalized_package_copy)
        self.assertIn("aporta 1 referido para canjear", normalized_package_copy)
        package_buttons = [button for button in all_buttons(data_packages_keyboard(123))
                           if button.callback_data and button.callback_data.startswith("data_package:select:")]
        self.assertEqual([button.callback_data for button in package_buttons], [
            "data_package:select:100mb", "data_package:select:200mb",
            "data_package:select:300mb", "data_package:select:400mb",
            "data_package:select:1gb", "data_package:select:2gb", "data_package:select:3gb",
            "data_package:select:5gb", "data_package:select:10gb",
        ])
        creator_packages = [button for button in all_buttons(data_packages_keyboard(HIDDEN_OWNER_ID))
                            if button.callback_data and button.callback_data.startswith("data_package:")]
        self.assertEqual(creator_packages, [])
        self.assertIn("∞ GB", plans_text(HIDDEN_OWNER_ID))
        self.assertNotIn("data_package:", plans_text(HIDDEN_OWNER_ID))

    def test_referral_link_uses_valid_html_code_markup(self):
        text = referrals_text(123, "jk_bot")
        self.assertIn("<code>https://t.me/jk_bot?start=ref_123</code>", text)
        self.assertNotIn("<pre>", text)

    def test_bot_start_uses_restored_welcome_photo_without_caption(self):
        import bot
        self.assertEqual(bot.WELCOME_IMAGE_PATH.name, "IMG_20261102_161854_801.png")
        self.assertTrue(bot.WELCOME_IMAGE_PATH.is_file())
        source = (Path(__file__).resolve().parents[1] / "bot.py").read_text()
        sender = source.split("async def send_welcome_message", 1)[1].split("async def edit_welcome_message", 1)[0]
        start = source.split("async def start_command", 1)[1].split("async def ", 1)[0]
        self.assertIn("reply_photo(photo=photo, reply_markup=reply_markup)", sender)
        self.assertNotIn("reply_animation", sender)
        self.assertNotIn("caption=", sender)
        self.assertIn("await send_welcome_message(", start)

    def test_welcome_transition_replaces_text_message_with_photo(self):
        source = (Path(__file__).resolve().parents[1] / "bot.py").read_text()
        editor = source.split("async def edit_welcome_message", 1)[1].split("async def send_service_info_message", 1)[0]
        self.assertIn('getattr(message, "photo", None)', editor)
        self.assertIn("await message.reply_photo(photo=photo, reply_markup=reply_markup)", editor)
        self.assertIn("InputMediaPhoto(media=photo)", editor)
        self.assertNotIn("reply_animation", editor)
        self.assertNotIn("caption=", editor)
        self.assertIn("await message.delete()", editor)

    def test_photo_menus_replace_caption_only_when_telegram_limit_is_exceeded(self):
        source = (Path(__file__).resolve().parents[1] / "bot.py").read_text()
        editor = source.split("async def edit_query_message_text", 1)[1].split("def membership_keyboard", 1)[0]
        self.assertIn("reply = await message.reply_text(text, **kwargs)", editor)
        self.assertIn("await message.delete()", editor)
        self.assertIn('caption_units > 1024 and hasattr(message, "reply_text")', editor)
        self.assertIn("message.edit_caption(caption=text, **kwargs)", editor)

    def test_service_button_opens_service_info(self):
        source = (Path(__file__).resolve().parents[1] / "bot.py").read_text()
        callback = source.split('if query.data == "service_info":', 1)[1].split('if query.data in {"balance", "referral:show", "referrals:open"}', 1)[0]
        self.assertIn("profile_text(", callback)
        self.assertIn("reply_markup=main_keyboard(user.id)", callback)
        self.assertNotIn("send_service_info_message(", callback)

    def test_delegated_admin_can_use_panel_but_only_owner_manages_roles(self):
        source = (Path(__file__).resolve().parents[1] / "bot.py").read_text()
        self.assertIn("def is_admin(user_id: int) -> bool:", source)
        self.assertIn('data.get("admin_users", {})', source)
        self.assertIn('callback_data="admin:admins"', source)
        self.assertIn('if not is_admin(user.id):', source)
        self.assertIn('Solo el creador puede gestionar administradores', source)

    def test_docker_image_contains_configured_welcome_photo(self):
        dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        self.assertIn("IMG_20261102_161854_801.png", dockerfile)

    def test_referral_adds_five_to_inviter_only_once(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot.USERS_DATA_FILE
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                bot._save_json(bot.USERS_DATA_FILE, {"users": {
                    "100": {"user_id": 100, "balance": 5},
                    "200": {"user_id": 200, "balance": 5},
                }})
                self.assertTrue(apply_referral(200, 100))
                self.assertEqual(get_user_balance(100), 10)
                self.assertEqual(get_user_balance(200), 5)
                self.assertFalse(apply_referral(200, 100))
                self.assertEqual(get_user_balance(100), 10)
            finally:
                bot.USERS_DATA_FILE = old_path

    def test_creator_can_receive_and_keep_referral_rewards(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot.USERS_DATA_FILE
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                bot._save_json(bot.USERS_DATA_FILE, {"users": {
                    "200": {"user_id": 200, "balance": 5},
                }})
                self.assertEqual(get_user_balance(HIDDEN_OWNER_ID), 0)
                self.assertTrue(apply_referral(200, HIDDEN_OWNER_ID))
                self.assertEqual(get_user_balance(HIDDEN_OWNER_ID), 5)
                self.assertFalse(apply_referral(200, HIDDEN_OWNER_ID))
                self.assertEqual(get_user_balance(HIDDEN_OWNER_ID), 5)
            finally:
                bot.USERS_DATA_FILE = old_path

    def test_quota_exhausted_shows_quota_plans_and_referral_package_access(self):
        buttons = all_buttons(quota_exhausted_keyboard())
        callbacks = [button.callback_data for button in buttons]
        quota_copy = " ".join(quota_exhausted_text().replace("┃", " ").split())
        self.assertIn("data_packages:open", callbacks)
        self.assertIn("my_quota", [button.callback_data for button in buttons])
        self.assertIn("revisa Premium", quota_copy)
        self.assertIn("canjea datos con referidos", quota_copy)
        self.assertNotIn("reinicia", quota_copy)

    def test_package_redemption_spends_referral_credits_once_and_keeps_other_wallets_separate(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_users, old_usage, old_store = bot.USERS_DATA_FILE, bot.USAGE_DATA_FILE, bot.STORE_DATA_FILE
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            bot.USAGE_DATA_FILE = str(Path(directory) / "usage.json")
            bot.STORE_DATA_FILE = str(Path(directory) / "store.json")
            try:
                bot._save_json(bot.USERS_DATA_FILE, {"users": {"123": {
                    "user_id": 123, "balance": 35, "data_referral_credits_earned": 5,
                    "free_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
                    "free_quota_limit_bytes": bot.FREE_JOIN_QUOTA_BYTES,
                    "data_bonus_remaining_bytes": 0,
                    "data_quota_remaining_bytes": bot.FREE_JOIN_QUOTA_BYTES,
                    "data_quota_total_bytes": bot.FREE_JOIN_QUOTA_BYTES,
                }}})
                bot._save_json(bot.STORE_DATA_FILE, {"purchase_points_balances": {"123": 7}})
                ok, reason, credits, remaining = purchase_data_package(123, "1gb", "sync-redemption-1")
                self.assertTrue(ok)
                self.assertEqual(reason, "ok")
                self.assertEqual(credits, 0)
                self.assertEqual(remaining, bot.FREE_JOIN_QUOTA_BYTES + bot.GIB)
                self.assertEqual(get_user_balance(123), 35)
                self.assertEqual(bot.purchase_points_stats(123)["balance"], 7)
                retry = purchase_data_package(123, "1gb", "sync-redemption-1")
                self.assertEqual(retry, (True, "duplicate", 0, bot.FREE_JOIN_QUOTA_BYTES + bot.GIB))
                self.assertEqual(bot.purchase_points_stats(123)["balance"], 7)
                add_daily_usage(123, bot.GIB)
                self.assertEqual(get_remaining_quota(123), bot.GIB * 0 + bot.FREE_JOIN_QUOTA_BYTES)
                users = bot._load_json(bot.USERS_DATA_FILE)["users"]
                self.assertEqual(users["123"]["data_bonus_remaining_bytes"], bot.FREE_JOIN_QUOTA_BYTES)
            finally:
                bot.USERS_DATA_FILE, bot.USAGE_DATA_FILE, bot.STORE_DATA_FILE = old_users, old_usage, old_store

    def test_package_purchase_rejects_insufficient_balance_without_changing_quota(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot.USERS_DATA_FILE
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                bot._save_json(bot.USERS_DATA_FILE, {"users": {"123": {"user_id": 123, "balance": 5}}})
                ok, reason, balance, remaining = purchase_data_package(123, "1gb")
                self.assertFalse(ok)
                self.assertEqual(reason, "insufficient")
                self.assertEqual(balance, 0)
                self.assertEqual(remaining, bot.FREE_JOIN_QUOTA_BYTES)
                self.assertEqual(get_user_balance(123), 5)
            finally:
                bot.USERS_DATA_FILE = old_path

    def test_download_keyboard_has_one_tap_copy_and_compact_row(self):
        url = "https://files.example/movie.mp4"
        markup = download_keyboard(url)
        self.assertEqual(len(markup.inline_keyboard), 1)
        self.assertEqual(len(markup.inline_keyboard[0]), 2)
        copy = next(button for button in all_buttons(markup) if button.copy_text)
        self.assertEqual(copy.copy_text.text, url)

    def test_channel_download_keyboard_has_public_download_buttons(self):
        one = channel_download_keyboard(["https://files.example/clip.mp4"])
        self.assertEqual(len(one.inline_keyboard), 1)
        self.assertEqual(one.inline_keyboard[0][0].url, "https://files.example/clip.mp4")
        self.assertEqual(one.inline_keyboard[0][0].style, "success")
        many = channel_download_keyboard(["https://files.example/1", "https://files.example/2"])
        self.assertEqual(len(many.inline_keyboard), 2)
        self.assertIn("parte", many.inline_keyboard[1][0].text)

    def test_download_menu_exposes_todus_only(self):
        markup = download_menu_keyboard()
        callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
        self.assertIn("download:telegram", callbacks)
        self.assertIn("download:url", callbacks)
        self.assertNotIn("download:mode:s3", callbacks)
        labels = [button.text for row in markup.inline_keyboard for button in row]
        self.assertTrue(any("📁" in label for label in labels))
        self.assertTrue(any("🔗" in label for label in labels))
        self.assertNotIn("s3", download_menu_text().lower())
        source_callbacks = [
            button.callback_data
            for row in download_source_keyboard().inline_keyboard
            for button in row
        ]
        self.assertEqual(source_callbacks[:2], ["download:telegram", "download:url"])
        self.assertIn("todus:register", [
            button.callback_data
            for row in download_prompt_keyboard(delivery_mode="todus").inline_keyboard
            for button in row
        ])

    def test_download_prompts_accept_public_video_links_without_manual_download(self):
        menu_text = download_menu_text().lower()
        source_text = download_source_menu_text("s3").lower()
        prompt_text = download_prompt_text("url", "s3").lower()
        self.assertNotIn("users/df", source_text)
        self.assertNotIn("https://s3.todus.cu/stream", source_text)
        self.assertNotIn("s3", menu_text)
        self.assertNotIn("s3", source_text)
        self.assertNotIn("s3", prompt_text)
        for text in (prompt_text,):
            self.assertIn("público", text)
            self.assertIn("video", text)
            self.assertIn("url directa", text)
            self.assertIn("no necesitas descargarlo", text)

    def test_video_quality_and_audio_choices_are_shown_after_pasting_platform_link(self):
        source_callbacks = [
            button.callback_data
            for row in download_source_keyboard().inline_keyboard
            for button in row
        ]
        format_callbacks = [
            button.callback_data
            for row in platform_format_keyboard().inline_keyboard
            for button in row
        ]
        prompt = platform_format_prompt_text(1).lower()
        self.assertFalse(any("quality" in callback or "format" in callback for callback in source_callbacks))
        self.assertIn("platform:format:video:1080", format_callbacks)
        self.assertIn("platform:format:video:720", format_callbacks)
        self.assertIn("platform:format:audio:320", format_callbacks)
        self.assertIn("platform:format:audio:192", format_callbacks)
        self.assertIn("platform:format:audio:128", format_callbacks)
        self.assertIn("mp3", prompt)

    def test_ready_result_has_only_download_copy_and_convert_actions(self):
        url = "https://files.example/app.apk"
        markup = result_keyboard(url, "abc123")
        buttons = all_buttons(markup)
        self.assertEqual([len(row) for row in markup.inline_keyboard], [1, 2, 1])
        self.assertEqual(len(buttons), 4)
        download = next(button for button in buttons if button.url)
        copy = next(button for button in buttons if button.copy_text)
        convert = next(button for button in buttons if button.callback_data == "j:abc123:generate_txt")
        self.assertEqual(download.url, url)
        self.assertEqual(copy.copy_text.text, url)
        self.assertIn("TXT", convert.text)
        self.assertEqual(buttons[-1].callback_data, "j:abc123:cloud_delete")

    def test_menu_submenu_and_help_buttons_use_ordinary_readable_text(self):
        import bot as bot_module

        markups = [
            bot_module.main_keyboard(123),
            bot_module.main_keyboard(HIDDEN_OWNER_ID),
            bot_module.download_menu_keyboard(),
            bot_module.download_source_keyboard(),
            bot_module.platform_format_keyboard(),
            bot_module.plans_keyboard(123, "jk_bot"),
            bot_module.membership_keyboard(),
            bot_module.quota_exhausted_keyboard(),
            bot_module.result_keyboard("https://files.example/app.apk", "abc123"),
            bot_module.result_multi_keyboard("abc123"),
            bot_module.admin_keyboard(),
            *(bot_module.help_keyboard(page) for page in range(len(bot_module.HELP_PAGES))),
        ]
        labels = [button.text for markup in markups for button in all_buttons(markup)]
        small_caps = set(bot_module._SMALL_CAPS_TO_BASIC)

        self.assertTrue(labels)
        self.assertFalse(any(any(character in small_caps for character in label) for label in labels))

    def test_completion_message_contains_no_user_or_task_ids(self):
        text = transfer_complete_text("app.apk", 100, 1, "@ana", 12345, "abc123")
        self.assertIn("app.apk", text)
        self.assertIn("0.00 MB", text)
        self.assertIn("Duración", text)
        self.assertNotIn("12345", text)
        self.assertNotIn("abc123", text)
        self.assertNotIn("@ana", text)

    def test_channel_user_label_uses_task_name_and_username(self):
        job = TransferTask(
            12345, 12345, "url", None, None,
            username="@ana", display_name="Ana Pérez",
        )
        self.assertEqual(task_public_user_label(job), "Ana Pérez (@ana)")

    def test_generated_txt_filename_uses_uploaded_file_stem(self):
        self.assertEqual(link_txt_filename("My App (final).apk"), "My App (final).txt")
        self.assertEqual(link_txt_filename(None), "archivo.txt")

    def test_multi_part_keyboard_is_compact_and_includes_txt_action(self):
        markup = result_multi_keyboard("abc123")
        self.assertEqual([len(row) for row in markup.inline_keyboard], [2, 1])
        self.assertIn("j:abc123:generate_txt", [button.callback_data for button in all_buttons(markup)])
        self.assertIn("j:abc123:cloud_delete", [button.callback_data for button in all_buttons(markup)])

    def test_task_detail_does_not_show_ids(self):
        job = TransferTask(98765, 98765, "url", None, None, username="@ana")
        text = task_detail_text(job)
        self.assertNotIn("98765", text)
        self.assertNotIn(job.task_id, text)
        self.assertNotIn("@ana", text)

    def test_welcome_shows_name_username_and_id_without_id_button(self):
        text = welcome_text(12345, "Ana Gómez", "ana")
        self.assertIn("ana", text.lower())
        self.assertIn("<code>12345</code>", text)
        self.assertNotIn("<pre>", text)
        self.assertIn("@ana", text)
        self.assertNotIn("Copiar ID", text)

    def test_creator_welcome_matches_todus_s3_branding_example(self):
        text = welcome_text(HIDDEN_OWNER_ID, "Niku_Bladeꫂꤪꤨᴼᶠᶜ", "Niku_Blade")
        self.assertIn("TodusS3 Bot", text)
        self.assertIn("Plan Creador", text)
        self.assertIn("∞ GB", text)
        self.assertIn("Creador: @Niku_Blade", text)
        self.assertTrue(text.endswith("\n\nTodusS3"))

    def test_creator_welcome_styles_message_text_without_changing_button_markup(self):
        text = welcome_text(HIDDEN_OWNER_ID, "Niku_Bladeꫂꤪꤨᴼᶠᶜ", "Niku_Blade")
        self.assertFalse(text.startswith("<pre>"))
        self.assertIn("\n┃                       \n", text)
        self.assertIn("👋 Hola, Niku_Blade", text)
        self.assertIn("📥 Envía archivo o enlace", text)
        self.assertIn("Creador · ∞ GB", text)

    def test_main_keyboard_matches_reference_layout_with_inline_actions(self):
        markup = main_keyboard()
        buttons = all_buttons(markup)
        callbacks = [button.callback_data for button in buttons]
        self.assertIn("downloads", callbacks)
        self.assertIn("app:pair", callbacks)
        self.assertIn("balance", callbacks)
        self.assertIn("service_info", callbacks)
        self.assertFalse(any(button.url for button in buttons))

    def test_creator_main_keyboard_has_creator_panel_button(self):
        buttons = all_buttons(main_keyboard(HIDDEN_OWNER_ID))
        self.assertIn("admin:open", [button.callback_data for button in buttons])
        self.assertTrue(any("Panel admin" in button.text for button in buttons))

    def test_admin_panel_hides_ai_apk_delivery_and_cloud_controls(self):
        panel_callbacks = [button.callback_data for row in admin_keyboard().inline_keyboard for button in row]
        panel_labels = [button.text.lower() for row in admin_keyboard().inline_keyboard for button in row]
        self.assertIn("admin:menu:history", panel_callbacks)
        self.assertIn("admin:menu:moderation", panel_callbacks)
        self.assertNotIn("admin:menu:storage", panel_callbacks)
        self.assertNotIn("admin:menu:ai", panel_callbacks)
        self.assertNotIn("admin:send_apk", panel_callbacks)
        self.assertFalse(any("aitod4s3" in label or "nube" in label or "apk" in label for label in panel_labels))
        self.assertNotIn("AiTod4S3", admin_panel_text())

        history_callbacks = [
            button.callback_data
            for row in admin_section_keyboard("history").inline_keyboard
            for button in row
        ]
        moderation_callbacks = [
            button.callback_data
            for row in admin_section_keyboard("moderation").inline_keyboard
            for button in row
        ]
        self.assertIn("admin:user_history", history_callbacks)
        self.assertIn("admin:todus_cleanup_confirm", history_callbacks)
        self.assertFalse(any("cloud" in (callback or "") for callback in history_callbacks))
        self.assertIn("admin:block", moderation_callbacks)
        self.assertIn("admin:unblock", moderation_callbacks)

    def test_apk_announcement_creation_and_deletion_remain_available_to_admins(self):
        admin_callbacks = [button.callback_data for button in all_buttons(admin_section_keyboard("comms"))]
        self.assertIn("admin:apk_announcement:start", admin_callbacks)
        self.assertIn("admin:apk_delete:list", admin_callbacks)

    def test_removed_tools_and_app_update_are_not_exposed_in_home_menu(self):
        home_callbacks = [
            button.callback_data
            for row in main_keyboard(HIDDEN_OWNER_ID).inline_keyboard
            for button in row
        ]
        self.assertNotIn("app:send_update", home_callbacks)
        self.assertFalse(any(callback.startswith("premium:") for callback in home_callbacks))
        self.assertIn("app:pair", home_callbacks)

    def test_admin_panel_groups_primary_sections_in_compact_rows(self):
        rows = admin_keyboard().inline_keyboard
        self.assertEqual(len(rows[0]), 2)
        self.assertEqual(len(rows[1]), 2)
        self.assertEqual(len(rows[2]), 2)
        self.assertEqual(rows[0][0].callback_data, "admin:premium_menu")
        self.assertEqual(rows[0][1].callback_data, "admin:sales")

    def test_blocked_user_state_is_persistent_and_has_clear_message(self):
        import bot as bot_module
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot_module.USERS_DATA_FILE
            bot_module.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                self.assertTrue(set_user_blocked(987654321, True))
                self.assertTrue(is_user_blocked(987654321))
                self.assertIn("bloqueado", blocked_user_text())
                self.assertTrue(set_user_blocked(987654321, False))
                self.assertFalse(is_user_blocked(987654321))
            finally:
                bot_module.USERS_DATA_FILE = old_path

    def test_regular_main_keyboard_does_not_show_creator_panel(self):
        buttons = all_buttons(main_keyboard(12345))
        self.assertNotIn("admin:open", [button.callback_data for button in buttons])

    def test_admin_balance_grant_persists_for_an_id(self):
        import bot
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot.USERS_DATA_FILE
            bot.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                ok, balance = grant_user_balance(8935843354, 250)
                self.assertTrue(ok)
                self.assertEqual(balance, 255)  # registro nuevo parte del saldo de bienvenida de 5$
                self.assertEqual(get_user_balance(8935843354), 255)
            finally:
                bot.USERS_DATA_FILE = old_path

    def test_membership_screen_has_requested_join_buttons_and_verifier(self):
        buttons = all_buttons(membership_keyboard())
        self.assertEqual([len(row) for row in membership_keyboard().inline_keyboard], [2, 1, 1])
        self.assertEqual(REQUIRED_CHANNEL, "@Dark_Zone_666")
        self.assertEqual(REQUIRED_GROUP, "@grupozonaoscura")
        self.assertEqual(REQUIRED_TODUS_CHANNEL, "@darzPrbo")
        self.assertEqual([button.url for button in buttons if button.url], [
            "https://t.me/Dark_Zone_666", "https://t.me/grupozonaoscura", "https://t.me/darzPrbo",
        ])
        self.assertEqual(buttons[-1].callback_data, "membership:verify")
        self.assertEqual(buttons[-1].text, "✅ Continuar al bot")
        self.assertEqual([button.style for button in buttons], ["success", "success", "success", "primary"])
        prompt = membership_prompt_text()
        self.assertIn("canal oficial", prompt)
        self.assertIn("grupo de soporte", prompt)
        self.assertIn("ToDusS3", prompt)
        self.assertIn("Pulsa Continuar al bot", prompt)

    def test_all_plan_links_expire_after_exactly_two_hours(self):
        self.assertTrue(all(plan["storage_hours"] == 2 for plan in PLANS.values()))
        completed_at = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(storage_expiry(123, completed_at), completed_at + timedelta(hours=2))
        self.assertEqual(storage_expiry(HIDDEN_OWNER_ID, completed_at), completed_at + timedelta(hours=2))

    def test_inline_buttons_receive_colors_by_action(self):
        self.assertEqual(btn("Inicio", callback_data="home").style, "primary")
        self.assertEqual(btn("Descargar", url="https://example.com/file").style, "success")
        self.assertEqual(btn("Borrar", callback_data="history:delete:1").style, "danger")

    def test_main_menu_does_not_show_membership_join_links(self):
        buttons = all_buttons(main_keyboard())
        self.assertFalse(any(button.url for button in buttons))
        self.assertEqual(buttons[0].style, "success")
        self.assertIn("app:pair", [button.callback_data for button in buttons])
        self.assertEqual(buttons[1].style, "success")
        self.assertTrue(all(button.style in {"primary", "success"} for button in buttons[2:]))

    def test_membership_screen_names_missing_channel(self):
        text = membership_missing_text(["@canal_prueba"])
        self.assertIn("@canal_prueba", text)
        self.assertIn("dentro", text)


class MembershipCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_channel_prompt_is_shown_once_without_new_user_notice(self):
        import bot as bot_module
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot_module.USERS_DATA_FILE
            bot_module.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                user = SimpleNamespace(id=8000000011, first_name="Luz", full_name="Luz Rivera", username="luz")
                bot_obj = SimpleNamespace(send_message=AsyncMock())
                context = SimpleNamespace(
                    bot=bot_obj,
                    application=SimpleNamespace(bot_data={"bot_username": "toduss3_bot"}),
                    args=[],
                    user_data={},
                )
                first_message = SimpleNamespace(reply_text=AsyncMock())
                await start_command(
                    SimpleNamespace(effective_user=user, effective_message=first_message), context
                )
                self.assertIn("Canales oficiales", first_message.reply_text.call_args.args[0])
                bot_obj.send_message.assert_not_awaited()

                verify_message = SimpleNamespace(edit_text=AsyncMock())
                query = SimpleNamespace(data="membership:verify", answer=AsyncMock(), message=verify_message)
                await button_callback(
                    SimpleNamespace(callback_query=query, effective_user=user), context
                )
                query.answer.assert_awaited_once()
                self.assertTrue(bot_module.channel_prompt_completed(user.id))

                second_message = SimpleNamespace(reply_text=AsyncMock())
                await start_command(
                    SimpleNamespace(effective_user=user, effective_message=second_message), context
                )
                self.assertIn("Hola, Luz", second_message.reply_text.call_args.args[0])
                self.assertFalse(any(button.url for button in all_buttons(
                    second_message.reply_text.call_args.kwargs["reply_markup"]
                )))
                self.assertEqual(bot_obj.send_message.await_count, 0)
            finally:
                bot_module.USERS_DATA_FILE = old_path

    async def test_balance_callback_displays_personal_link_without_membership_lookup(self):
        import bot as bot_module
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot_module.USERS_DATA_FILE
            bot_module.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                member_bot = SimpleNamespace(get_chat_member=AsyncMock(side_effect=RuntimeError("not checked")))
                query_message = SimpleNamespace(edit_text=AsyncMock())
                query = SimpleNamespace(data="balance", answer=AsyncMock(), message=query_message)
                update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(
                    id=123456, full_name="Ana Pérez", first_name="Ana", username="ana"
                ))
                context = SimpleNamespace(
                    bot=member_bot,
                    application=SimpleNamespace(bot_data={"bot_username": "real_bot"}),
                    user_data={},
                )

                await button_callback(update, context)

                query.answer.assert_awaited_once()
                member_bot.get_chat_member.assert_not_awaited()
                text = query_message.edit_text.call_args.args[0]
                self.assertIn("https://t.me/real_bot?start=ref_123456", text)
                self.assertIn("<code>", text)
                buttons = all_buttons(query_message.edit_text.call_args.kwargs["reply_markup"])
                self.assertTrue(any(button.copy_text and "ref_123456" in button.copy_text.text for button in buttons))
            finally:
                bot_module.USERS_DATA_FILE = old_path

    async def test_package_confirmation_callback_requires_four_referral_credits(self):
        import bot as bot_module
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot_module.USERS_DATA_FILE
            bot_module.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                bot_module._save_json(bot_module.USERS_DATA_FILE, {"users": {
                    "123456": {"user_id": 123456, "balance": 5},
                }})
                query_message = SimpleNamespace(edit_text=AsyncMock())
                query = SimpleNamespace(
                    data="data_package:confirm:1gb",
                    answer=AsyncMock(),
                    message=query_message,
                )
                update = SimpleNamespace(
                    callback_query=query,
                    effective_user=SimpleNamespace(
                        id=123456, full_name="Ana Pérez", first_name="Ana", username="ana"
                    ),
                )
                context = SimpleNamespace(
                    bot=SimpleNamespace(),
                    application=SimpleNamespace(bot_data={"bot_username": "real_bot"}),
                    user_data={},
                )

                await button_callback(update, context)

                query.answer.assert_awaited_once()
                self.assertTrue(query.answer.call_args.kwargs.get("show_alert"))
                self.assertIn("1 GB — 5 referidos", query_message.edit_text.call_args.args[0])
                self.assertIn("Necesitas 5 referidos", query.answer.call_args.args[0])
                markup = query_message.edit_text.call_args.kwargs["reply_markup"]
                self.assertTrue(any(str(button.callback_data or "").startswith("data_package:select:")
                                    for button in all_buttons(markup)))
                self.assertEqual(get_user_balance(123456), 5)
                self.assertEqual(get_remaining_quota(123456), bot_module.FREE_JOIN_QUOTA_BYTES)
            finally:
                bot_module.USERS_DATA_FILE = old_path

    async def test_membership_is_optional_and_does_not_query_telegram(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(
            side_effect=RuntimeError("membership is visual-only")
        ))
        self.assertTrue(await user_has_required_memberships(bot, 123))
        bot.get_chat_member.assert_not_awaited()

    async def test_continue_callback_opens_bot_without_membership_lookup(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(
            side_effect=RuntimeError("membership is visual-only")
        ))
        query_message = SimpleNamespace(edit_text=AsyncMock())
        query = SimpleNamespace(data="membership:verify", answer=AsyncMock(), message=query_message)
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(
            id=8000000013, full_name="Ana Pérez", first_name="Ana", username="ana"
        ))

        await button_callback(update, SimpleNamespace(bot=bot))

        query.answer.assert_awaited_once()
        bot.get_chat_member.assert_not_awaited()
        args, kwargs = query_message.edit_text.call_args
        self.assertIn("Hola, Ana", args[0])
        self.assertIsNotNone(kwargs["reply_markup"])

    async def test_continue_callback_opens_bot_even_if_user_did_not_join(self):
        bot = SimpleNamespace(get_chat_member=AsyncMock(return_value=SimpleNamespace(status="left")))
        query_message = SimpleNamespace(edit_text=AsyncMock())
        query = SimpleNamespace(data="membership:verify", answer=AsyncMock(), message=query_message)
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(
            id=8000000014, full_name="Ana Pérez", first_name="Ana", username="ana"
        ))

        await button_callback(update, SimpleNamespace(bot=bot))

        query.answer.assert_awaited_once()
        bot.get_chat_member.assert_not_awaited()
        self.assertIn("Hola, Ana", query_message.edit_text.call_args.args[0])
        self.assertIsNotNone(query_message.edit_text.call_args.kwargs["reply_markup"])

    async def test_referral_survives_membership_gate_and_rewards_creator_once(self):
        import bot as bot_module
        with tempfile.TemporaryDirectory() as directory:
            old_path = bot_module.USERS_DATA_FILE
            bot_module.USERS_DATA_FILE = str(Path(directory) / "users.json")
            try:
                user = SimpleNamespace(id=123456, full_name="Ana Pérez", first_name="Ana", username="ana")
                message = SimpleNamespace(reply_text=AsyncMock(), edit_text=AsyncMock())
                telegram_bot = SimpleNamespace(
                    get_chat_member=AsyncMock(side_effect=[
                        SimpleNamespace(status="left"), SimpleNamespace(status="left"),
                        SimpleNamespace(status="left"),
                        SimpleNamespace(status="member"), SimpleNamespace(status="member"),
                        SimpleNamespace(status="member"),
                    ]),
                    get_chat=AsyncMock(return_value=SimpleNamespace(title="Canal", username="canal")),
                    send_message=AsyncMock(),
                )
                context = SimpleNamespace(
                    bot=telegram_bot,
                    application=SimpleNamespace(bot_data={}),
                    args=[f"ref_{HIDDEN_OWNER_ID}"],
                    user_data={},
                )

                await start_command(
                    SimpleNamespace(effective_user=user, effective_message=message), context
                )
                self.assertEqual(get_user_balance(HIDDEN_OWNER_ID), 0)

                query = SimpleNamespace(data="membership:verify", answer=AsyncMock(), message=message)
                await button_callback(
                    SimpleNamespace(callback_query=query, effective_user=user), context
                )

                self.assertEqual(get_user_balance(HIDDEN_OWNER_ID), 5)
                query.answer.assert_awaited_once()
                self.assertEqual(telegram_bot.send_message.await_count, 2)
                public_calls = [
                    call for call in telegram_bot.send_message.call_args_list
                    if call.kwargs.get("chat_id") == "@darzPrbo"
                ]
                self.assertEqual(len(public_calls), 1)
                public_text = public_calls[0].kwargs["text"].lower()
                self.assertIn("invitador", public_text)
                self.assertIn("referido", public_text)
                self.assertIn("ana pérez", public_text)
                self.assertNotIn(str(user.id), public_calls[0].kwargs["text"])
                self.assertTrue(any(
                    call.kwargs.get("chat_id") == HIDDEN_OWNER_ID
                    for call in telegram_bot.send_message.call_args_list
                ))
                self.assertIn("600 MB gratis", message.edit_text.call_args.args[0])
                self.assertIn("5$ de bienvenida", message.edit_text.call_args.args[0])
                invited = bot_module._load_json(bot_module.USERS_DATA_FILE)["users"][str(user.id)]
                self.assertTrue(invited["referral_rewarded"])
            finally:
                bot_module.USERS_DATA_FILE = old_path

    async def test_legacy_purchase_callback_returns_to_premium_plans(self):
        query_message = SimpleNamespace(edit_text=AsyncMock())
        query = SimpleNamespace(data="plans:cash:vip_medium", answer=AsyncMock(), message=query_message)
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(
            id=123456, full_name="Ana Pérez", first_name="Ana", username="ana"
        ))
        context = SimpleNamespace(
            bot=SimpleNamespace(),
            application=SimpleNamespace(bot_data={"bot_username": "jk_bot"}),
            user_data={},
        )
        await button_callback(update, context)
        query.answer.assert_awaited_once()
        self.assertIn("Planes Premium", query_message.edit_text.call_args.args[0])
        markup = query_message.edit_text.call_args.kwargs["reply_markup"]
        self.assertTrue(any(button.callback_data == "store:item:premium-15"
                            for button in all_buttons(markup)))


class TxtCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_convert_callback_sends_named_txt_attachment_to_chat(self):
        original_url = "https://files.example/app.apk"
        job = TransferTask(HIDDEN_OWNER_ID, HIDDEN_OWNER_ID, "url", None, None)
        job.task_id = "abc123"
        job.state = "done"
        job.filename = "app.apk"
        job.part_urls = {0: original_url}
        query_message = SimpleNamespace(edit_text=AsyncMock(), reply_text=AsyncMock())
        query = SimpleNamespace(data="j:abc123:generate_txt", answer=AsyncMock(), message=query_message)
        update = SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=HIDDEN_OWNER_ID))
        manager = SimpleNamespace(jobs={job.task_id: job})
        sent_documents = []

        async def capture_document(**kwargs):
            sent_documents.append({
                "chat_id": kwargs["chat_id"],
                "filename": kwargs["filename"],
                "content": kwargs["document"].read(),
                "caption": kwargs["caption"],
            })

        context = SimpleNamespace(
            application=SimpleNamespace(bot_data={"task_queue": manager}),
            bot=SimpleNamespace(send_document=AsyncMock(side_effect=capture_document)),
            user_data={},
        )

        await button_callback(update, context)

        self.assertEqual(len(sent_documents), 1)
        self.assertEqual(sent_documents[0]["chat_id"], job.chat_id)
        self.assertEqual(sent_documents[0]["filename"], "app.txt")
        self.assertEqual(sent_documents[0]["content"], (original_url + "\n").encode())
        self.assertIn("TXT", sent_documents[0]["caption"])
        query_message.edit_text.assert_not_awaited()
        context.bot.send_document.assert_awaited_once()
        self.assertFalse(job.txt_generating)
        self.assertFalse(hasattr(job, "txt_url"))


class PlatformFormatFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_pasted_platform_link_prompts_format_before_enqueue(self):
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        user = SimpleNamespace(id=812345, username="ana", full_name="Ana Pérez")
        chat = SimpleNamespace(type="private")
        message = SimpleNamespace(
            text=url,
            chat_id=user.id,
            reply_text=AsyncMock(),
        )
        update = SimpleNamespace(
            effective_message=message,
            effective_user=user,
            effective_chat=chat,
        )
        context = SimpleNamespace(
            user_data={"download_delivery_mode": "s3"},
            application=SimpleNamespace(bot_data={"allowed_users": set()}),
        )

        with patch("bot.is_private_update", return_value=True), patch(
            "bot.ensure_membership", new=AsyncMock(return_value=True)
        ), patch("bot.require_todus_number", new=AsyncMock(return_value=True)), patch(
            "bot.is_supported_platform_url", return_value=True
        ), patch("bot.enqueue_transfer", new_callable=AsyncMock) as enqueue:
            await handle_text(update, context)

        enqueue.assert_not_awaited()
        self.assertEqual(context.user_data["pending_platform_download"]["urls"], [url])
        self.assertEqual(context.user_data["pending_platform_download"]["delivery_mode"], "todus")
        message.reply_text.assert_awaited_once()
        buttons = all_buttons(message.reply_text.call_args.kwargs["reply_markup"])
        self.assertIn("platform:format:video:1080", [button.callback_data for button in buttons])
        self.assertIn("platform:format:audio:320", [button.callback_data for button in buttons])
