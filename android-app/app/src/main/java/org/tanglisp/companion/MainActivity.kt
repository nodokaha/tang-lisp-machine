package org.tanglisp.companion

import android.app.Activity
import android.app.AlertDialog
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.text.Spannable
import android.text.SpannableString
import android.text.style.BackgroundColorSpan
import android.text.style.ForegroundColorSpan
import android.view.KeyEvent
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import com.hoho.android.usbserial.driver.UsbSerialPort
import com.hoho.android.usbserial.driver.UsbSerialProber
import com.hoho.android.usbserial.util.SerialInputOutputManager
import java.io.IOException

/**
 * TangLisp companion v0: a USB serial console for the Tang Primer 25K dock.
 *
 * The dock's BL616 debugger enumerates as an FTDI FT2232 (VID 0x0403,
 * PID 0x6010). Port index 1 (channel B) is wired to the FPGA UART at
 * 115200 8N1. Established hardware fact: nothing flows until DTR is
 * asserted, so connect() sets DTR immediately after opening the port.
 */
class MainActivity : Activity(), SerialInputOutputManager.Listener {

    companion object {
        private const val ACTION_USB_PERMISSION = "org.tanglisp.companion.USB_PERMISSION"
        private const val VENDOR_ID = 0x0403
        private const val PRODUCT_ID = 0x6010
        private const val PORT_INDEX = 1 // FT2232 channel B = FPGA UART
        private const val BAUD = 115200
        private const val WRITE_TIMEOUT_MS = 1000
        private const val MAX_CONSOLE_CHARS = 32_000
        private const val REQ_PICK_FILE = 4101
        private const val REQ_PICK_FLASH = 4102
        private const val REQ_PICK_TEXT = 4103
        private const val TEXT_CHUNK_BYTES = 1
        private const val TEXT_CHUNK_MS = 3L
        private const val MAX_SEND_BYTES = 65_536
        private const val MAX_FLASH_BYTES = 8 * 1024 * 1024
        // Screen frames (SCREEN-PROTOCOL.md v1): the board's
        // (scr-flush) wraps a 40x15 char+attr grid in these markers.
        private const val SCR_BEGIN = "#SCR#"
        private const val SCR_END = "#END#"
        private const val SCR_MAX_FRAME_BYTES = 16_384
    }

    private lateinit var statusText: TextView
    private lateinit var statusLamp: android.view.View
    private lateinit var consoleText: TextView
    private lateinit var consoleScroll: ScrollView
    private lateinit var inputField: EditText
    private lateinit var connectButton: Button

    // ---- v0.8: keyboard direct mode, screen receiver, tool panels ----
    private lateinit var keyboardSwitch: Switch
    private lateinit var screenText: TextView
    @Volatile private var keyboardMode = false

    private enum class Tool { CONSOLE, SCREEN, SEND_FILE, SEND_TEXT, FLASH, WORLD, MONITOR }

    private var currentTool = Tool.CONSOLE
    private val toolButtons = mutableMapOf<Tool, Button>()
    private val toolPanels = mutableMapOf<Tool, android.view.View>()

    // ---- v0.9: SECD monitor panel ----
    private lateinit var monNameField: EditText
    private lateinit var monDstField: EditText
    private lateinit var monBodyField: EditText
    @Volatile private var saveEchoActive = false
    private val echoRx = ArrayDeque<Byte>()

    // Screen model: the last complete frame, as chars + reversed
    // flags. Bytes of a partial frame wait in scrBuf (see
    // extractScreenFrames).
    private val scrBuf = mutableListOf<Byte>()
    private var scrCols = 40
    private var scrRows = 15
    private var scrChars: Array<CharArray> = Array(scrRows) { CharArray(scrCols) { ' ' } }
    private var scrRev: Array<BooleanArray> = Array(scrRows) { BooleanArray(scrCols) }

    private var port: UsbSerialPort? = null
    private var ioManager: SerialInputOutputManager? = null

    // ---- live world fetch: (dump) on the board answers with a
    // "WORLD-BEGIN <bytes>" line followed by the raw heap image.
    // Incoming serial data is diverted into the capture while a
    // fetch is in flight; everything else still reaches the console.
    private enum class Capture { IDLE, SEEKING, RECEIVING }

    @Volatile private var captureState = Capture.IDLE
    private val seekBuf = mutableListOf<Byte>()
    private var captureBuf: ByteArray? = null
    private var captureFilled = 0
    private val uiHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private var captureTimeout: Runnable? = null

    // ---- file send: the on-card Lisp driver (SDW1..6.LSP) receives
    // a file over the UART. Flow: (load SDWn.LSP) x6, then
    // (recv-file (quote (<11 name bytes>)) <len>) and wait for the
    // driver's STORE-READY line, stream the payload in paced
    // chunks, then wait for the result prompt.
    private enum class SendFlow { IDLE, LOAD_DRIVER, WAIT_READY, STREAM, WAIT_DONE }

    // ---- text send: stream a text file as console input, one line
    // per REPL prompt ("> " starts a form, "... " continues it).
    // This is the bootstrap path: on a card with no SDW driver yet,
    // SDWALL.LSP (SDW1..6 rendered for typing) goes in this way and
    // defines (recv-file) in RAM; Send file can then persist files.
    private enum class TextFlow { IDLE, SENDING }

    @Volatile private var textState = TextFlow.IDLE
    private var textLines: List<String>? = null
    private var textIndex = 0
    private var textName = ""
    private val textRx = StringBuilder()
    private var textTimeout: Runnable? = null
    // Within-line pacing: the board echoes every received char with
    // a blocking putc_, so its RX service rate is about one byte
    // per frame time, and the UART holding register holds exactly
    // one byte. Any burst at full baud rate can overrun it — a
    // single lost ')' leaves the REPL waiting for the rest of the
    // form forever (every later line is swallowed as a "... "
    // continuation). v0.7.1's 16-byte chunks still burst at full
    // speed within the chunk; the only safe unit is one byte at a
    // time, a few ms apart (the board then has ~30x margin).
    private var textSendingLine = false
    private var textCharIdx = 0

    // ---- config flash burn (JTAG, see FlashWriter.kt) ----
    private var flasher: Gw5aFlasher? = null
    @Volatile private var flashRunning = false
    private var pendingFlashImage: ByteArray? = null
    private var pendingFlashAfterPermission = false
    private var wakeLock: android.os.PowerManager.WakeLock? = null
    private lateinit var flashButton: Button
    private lateinit var flashProgress: android.widget.ProgressBar

    @Volatile private var sendState = SendFlow.IDLE
    private var sendStep = 0
    private var sendPayload: ByteArray? = null
    private var sendName83: List<Int> = emptyList()
    private var sendDisplayName = ""
    private var sendOffset = 0
    private val rxScan = StringBuilder()
    private var sendTimeout: Runnable? = null

    private val usbReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.action) {
                ACTION_USB_PERMISSION -> {
                    val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
                    val device: UsbDevice? = intent.parcelableExtra(UsbManager.EXTRA_DEVICE)
                    if (granted && device != null) {
                        if (pendingFlashAfterPermission) {
                            pendingFlashAfterPermission = false
                            startFlashBurn(device)
                        } else {
                            openPort(device)
                        }
                    } else {
                        pendingFlashAfterPermission = false
                        setStatus("USB permission denied")
                    }
                }
                UsbManager.ACTION_USB_DEVICE_DETACHED -> {
                    val device: UsbDevice? = intent.parcelableExtra(UsbManager.EXTRA_DEVICE)
                    if (device != null && device.vendorId == VENDOR_ID && device.productId == PRODUCT_ID) {
                        disconnect()
                        setStatus("Device detached")
                    }
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        statusText = findViewById(R.id.statusText)
        statusLamp = findViewById(R.id.statusLamp)
        consoleText = findViewById(R.id.consoleText)
        consoleScroll = findViewById(R.id.consoleScroll)
        inputField = findViewById(R.id.inputField)
        connectButton = findViewById(R.id.connectButton)

        connectButton.setOnClickListener {
            if (port != null) disconnect() else findAndConnect()
        }
        findViewById<Button>(R.id.worldButton).setOnClickListener {
            if (port == null) {
                startActivity(Intent(this, WorldActivity::class.java))
            } else if (sendState != SendFlow.IDLE || textState != TextFlow.IDLE) {
                setStatus("A transfer is running")
            } else {
                startWorldFetch()
            }
        }
        findViewById<Button>(R.id.sendFileButton).setOnClickListener {
            if (port == null) {
                setStatus("Not connected")
            } else if (sendState != SendFlow.IDLE) {
                setStatus("A file send is already running")
            } else if (textState != TextFlow.IDLE) {
                setStatus("A text send is already running")
            } else {
                val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "*/*"
                }
                startActivityForResult(pick, REQ_PICK_FILE)
            }
        }
        findViewById<Button>(R.id.sendTextButton).setOnClickListener {
            if (port == null) {
                setStatus("Not connected")
            } else if (textState != TextFlow.IDLE) {
                setStatus("A text send is already running")
            } else if (sendState != SendFlow.IDLE) {
                setStatus("A file send is already running")
            } else {
                val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "*/*"
                }
                startActivityForResult(pick, REQ_PICK_TEXT)
            }
        }
        flashProgress = findViewById(R.id.flashProgress)
        flashButton = findViewById(R.id.flashButton)
        flashButton.setOnClickListener {
            if (flashRunning) {
                flasher?.cancelled = true
                setStatus("Cancelling flash...")
                return@setOnClickListener
            }
            if (captureState != Capture.IDLE || sendState != SendFlow.IDLE ||
                textState != TextFlow.IDLE
            ) {
                setStatus("Another transfer is running")
                return@setOnClickListener
            }
            val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "*/*"
            }
            startActivityForResult(pick, REQ_PICK_FLASH)
        }
        findViewById<Button>(R.id.sendButton).setOnClickListener { sendInput() }
        inputField.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == EditorInfo.IME_ACTION_SEND) {
                sendInput()
                true
            } else {
                false
            }
        }

        // Boot-launcher keys: digits go out as single bytes, no newline,
        // because the on-device menu reads exactly one keypress.
        val digitButtons = listOf(
            R.id.key0 to '0', R.id.key1 to '1', R.id.key2 to '2', R.id.key3 to '3',
            R.id.key4 to '4', R.id.key5 to '5', R.id.key6 to '6', R.id.key7 to '7',
            R.id.key8 to '8', R.id.key9 to '9'
        )
        for ((id, digit) in digitButtons) {
            findViewById<Button>(id).setOnClickListener { writeBytes(byteArrayOf(digit.code.toByte())) }
        }
        findViewById<Button>(R.id.keyEnter).setOnClickListener { writeBytes("\n".toByteArray()) }

        // ---- v0.8 wiring: keyboard direct mode toggle ----
        keyboardSwitch = findViewById(R.id.keyboardSwitch)
        keyboardSwitch.setOnCheckedChangeListener { _, checked ->
            keyboardMode = checked
            setStatus(
                if (checked) "Keyboard direct mode on" else "Keyboard direct mode off"
            )
        }

        // ---- v0.8 wiring: screen panel buttons (SCREEN-PROTOCOL v1:
        // NEXT = 'n', OK = CR, BACK = 'b', all through the pacer) ----
        screenText = findViewById(R.id.screenText)
        findViewById<Button>(R.id.screenNextButton).setOnClickListener {
            writePaced("n".toByteArray())
        }
        findViewById<Button>(R.id.screenOkButton).setOnClickListener {
            writePaced("\r".toByteArray())
        }
        findViewById<Button>(R.id.screenBackButton).setOnClickListener {
            writePaced("b".toByteArray())
        }
        renderScreen()

        // ---- v0.9 wiring: SECD monitor panel ----
        monNameField = findViewById(R.id.monNameField)
        monDstField = findViewById(R.id.monDstField)
        monBodyField = findViewById(R.id.monBodyField)
        findViewById<Button>(R.id.monLsButton).setOnClickListener { monCommand("(ls)") }
        findViewById<Button>(R.id.monFreeButton).setOnClickListener { monCommand("(free)") }
        findViewById<Button>(R.id.monHelpButton).setOnClickListener { monCommand("(help)") }
        findViewById<Button>(R.id.monRunButton).setOnClickListener {
            monNameCommand("run")
        }
        findViewById<Button>(R.id.monCatButton).setOnClickListener {
            monNameCommand("cat")
        }
        findViewById<Button>(R.id.monRmButton).setOnClickListener {
            monNameCommand("rm")
        }
        findViewById<Button>(R.id.monCpButton).setOnClickListener {
            monPairCommand("cp")
        }
        findViewById<Button>(R.id.monMvButton).setOnClickListener {
            monPairCommand("mv")
        }
        findViewById<Button>(R.id.monSaveButton).setOnClickListener { startMonitorSave() }

        // ---- v0.8 wiring: Flipper-style tool launcher ----
        toolButtons[Tool.CONSOLE] = findViewById(R.id.toolConsole)
        toolButtons[Tool.SCREEN] = findViewById(R.id.toolScreen)
        toolButtons[Tool.SEND_FILE] = findViewById(R.id.toolSendFile)
        toolButtons[Tool.SEND_TEXT] = findViewById(R.id.toolSendText)
        toolButtons[Tool.FLASH] = findViewById(R.id.toolFlash)
        toolButtons[Tool.WORLD] = findViewById(R.id.toolWorld)
        toolButtons[Tool.MONITOR] = findViewById(R.id.toolMonitor)
        toolPanels[Tool.CONSOLE] = findViewById(R.id.panelConsole)
        toolPanels[Tool.SCREEN] = findViewById(R.id.panelScreen)
        toolPanels[Tool.SEND_FILE] = findViewById(R.id.panelSendFile)
        toolPanels[Tool.SEND_TEXT] = findViewById(R.id.panelSendText)
        toolPanels[Tool.FLASH] = findViewById(R.id.panelFlash)
        toolPanels[Tool.WORLD] = findViewById(R.id.panelWorld)
        toolPanels[Tool.MONITOR] = findViewById(R.id.panelMonitor)
        for ((tool, button) in toolButtons) {
            button.setOnClickListener { selectTool(tool) }
        }
        selectTool(Tool.CONSOLE)

        val filter = IntentFilter().apply {
            addAction(ACTION_USB_PERMISSION)
            addAction(UsbManager.ACTION_USB_DEVICE_DETACHED)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(usbReceiver, filter, RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("UnspecifiedRegisterReceiverFlag")
            registerReceiver(usbReceiver, filter)
        }

        // Launched by plugging the dock in (USB_DEVICE_ATTACHED intent).
        val device: UsbDevice? = intent.parcelableExtra(UsbManager.EXTRA_DEVICE)
        if (device != null) {
            requestPermissionOrOpen(device)
        } else {
            findDevice()?.let { setStatus("Found FT2232 — tap Connect") }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val device: UsbDevice? = intent.parcelableExtra(UsbManager.EXTRA_DEVICE)
        if (device != null) requestPermissionOrOpen(device)
    }

    @Deprecated("framework-only app: the classic result callback is fine")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (resultCode != RESULT_OK) return
        if (requestCode != REQ_PICK_FILE && requestCode != REQ_PICK_FLASH &&
            requestCode != REQ_PICK_TEXT
        ) return
        val uri = data?.data ?: return
        val name = queryDisplayName(uri) ?: "FILE.BIN"
        val bytes = try {
            contentResolver.openInputStream(uri)?.use { it.readBytes() }
        } catch (e: Exception) {
            null
        }
        if (bytes == null) {
            setStatus("Could not read the picked file")
            return
        }
        when (requestCode) {
            REQ_PICK_FILE -> startFileSend(name, bytes)
            REQ_PICK_TEXT -> startTextSend(name, bytes)
            else -> confirmFlash(name, bytes)
        }
    }

    // ---- config flash burn ----

    private fun md5Hex(data: ByteArray): String {
        val d = java.security.MessageDigest.getInstance("MD5").digest(data)
        return d.joinToString("") { "%02x".format(it) }
    }

    private fun confirmFlash(name: String, bytes: ByteArray) {
        if (bytes.isEmpty() || bytes.size > MAX_FLASH_BYTES) {
            setStatus("Bad flash image size: ${bytes.size}")
            return
        }
        AlertDialog.Builder(this)
            .setTitle("Burn config flash?")
            .setMessage(
                "$name\n${bytes.size} bytes\nMD5 ${md5Hex(bytes)}\n\n" +
                    "This erases and rewrites the FPGA config flash via JTAG " +
                    "(about 10 minutes). The board stops until the burn " +
                    "finishes and then boots the new image. The USB " +
                    "debugger itself is never written."
            )
            .setPositiveButton("Burn") { _, _ ->
                pendingFlashImage = bytes
                val device = findDevice()
                if (device == null) {
                    setStatus("FT2232 (0403:6010) not found")
                    pendingFlashImage = null
                } else {
                    val manager = getSystemService(UsbManager::class.java)
                    if (manager.hasPermission(device)) {
                        startFlashBurn(device)
                    } else {
                        pendingFlashAfterPermission = true
                        requestPermissionOrOpen(device)
                    }
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun startFlashBurn(device: UsbDevice) {
        val image = pendingFlashImage ?: return
        pendingFlashImage = null
        if (port != null) {
            disconnect()
            appendConsole("\n[flash: console disconnected]\n")
        }
        val manager = getSystemService(UsbManager::class.java)
        val jtag = JtagPort(manager, device)
        val f = Gw5aFlasher(
            jtag,
            log = { line -> runOnUiThread { appendConsole("[flash] $line\n") } },
            progress = { phase, pct ->
                runOnUiThread {
                    flashProgress.progress = pct
                    setStatus("Flash: $phase ($pct%)")
                }
            }
        )
        flasher = f
        flashRunning = true
        flashButton.text = "Cancel flash"
        flashProgress.progress = 0
        flashProgress.visibility = android.view.View.VISIBLE
        // The wake lock is a nice-to-have (keep the CPU awake during
        // the ~10 min burn); never let it take the flow down.
        wakeLock = try {
            val pm = getSystemService(android.os.PowerManager::class.java)
            pm.newWakeLock(
                android.os.PowerManager.PARTIAL_WAKE_LOCK, "tanglisp:flash"
            ).apply { acquire(20 * 60 * 1000L) }
        } catch (e: Exception) {
            appendConsole("[flash] wake lock unavailable: ${e.message}\n")
            null
        }
        appendConsole("[flash: burning ${image.size} bytes, keep the app open]\n")
        setStatus("Flash: starting")
        Thread {
            var result: String? = null
            var error: String? = null
            try {
                f.burn(image)
                result = "Flash complete - board rebooted on the new image"
            } catch (e: FlashException) {
                error = e.message
            } catch (e: Exception) {
                error = "unexpected: ${e.message}"
            } finally {
                try { jtag.close() } catch (_: Exception) {}
            }
            runOnUiThread {
                flashRunning = false
                flasher = null
                flashButton.text = "Flash"
                flashProgress.visibility = android.view.View.GONE
                try { wakeLock?.release() } catch (_: Exception) {}
                wakeLock = null
                if (result != null) {
                    appendConsole("[flash] $result\n")
                    setStatus(result)
                } else {
                    appendConsole("[flash] FAILED: $error\n")
                    setStatus("Flash failed: $error")
                }
            }
        }.start()
    }

    private fun queryDisplayName(uri: android.net.Uri): String? {
        return try {
            contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0 && cursor.moveToFirst()) cursor.getString(idx) else null
            }
        } catch (e: Exception) {
            null
        }
    }

    override fun onDestroy() {
        flasher?.cancelled = true
        disconnect()
        unregisterReceiver(usbReceiver)
        super.onDestroy()
    }

    // ---- connection handling ----

    private fun findDevice(): UsbDevice? {
        val manager = getSystemService(UsbManager::class.java)
        return manager.deviceList.values.firstOrNull {
            it.vendorId == VENDOR_ID && it.productId == PRODUCT_ID
        }
    }

    private fun findAndConnect() {
        val device = findDevice()
        if (device == null) {
            setStatus("FT2232 (0403:6010) not found")
            return
        }
        requestPermissionOrOpen(device)
    }

    private fun requestPermissionOrOpen(device: UsbDevice) {
        val manager = getSystemService(UsbManager::class.java)
        if (manager.hasPermission(device)) {
            openPort(device)
        } else {
            setStatus("Requesting USB permission…")
            val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                PendingIntent.FLAG_MUTABLE
            } else {
                0
            }
            val permissionIntent = PendingIntent.getBroadcast(
                this, 0, Intent(ACTION_USB_PERMISSION).setPackage(packageName), flags
            )
            manager.requestPermission(device, permissionIntent)
        }
    }

    private fun openPort(device: UsbDevice) {
        if (port != null) return
        val manager = getSystemService(UsbManager::class.java)
        val driver = UsbSerialProber.getDefaultProber().probeDevice(device)
        if (driver == null) {
            setStatus("No serial driver for this device")
            return
        }
        if (driver.ports.size <= PORT_INDEX) {
            setStatus("Device has ${driver.ports.size} port(s), need index $PORT_INDEX")
            return
        }
        val connection = manager.openDevice(device)
        if (connection == null) {
            setStatus("Could not open USB device")
            return
        }
        val serialPort = driver.ports[PORT_INDEX]
        try {
            serialPort.open(connection)
            serialPort.setParameters(
                BAUD,
                UsbSerialPort.DATABITS_8,
                UsbSerialPort.STOPBITS_1,
                UsbSerialPort.PARITY_NONE
            )
            // The BL616 UART bridge delivers nothing until DTR is on.
            serialPort.setDTR(true)
        } catch (e: IOException) {
            setStatus("Open failed: ${e.message}")
            try { serialPort.close() } catch (_: IOException) {}
            return
        }
        port = serialPort
        ioManager = SerialInputOutputManager(serialPort, this).also { it.start() }
        connectButton.text = "Disconnect"
        statusLamp.setBackgroundResource(R.drawable.lamp_on)
        setStatus("Connected: port $PORT_INDEX @ $BAUD 8N1, DTR on")
    }

    private fun disconnect() {
        scrBuf.clear()
        sendState = SendFlow.IDLE
        sendTimeout?.let { uiHandler.removeCallbacks(it) }
        textState = TextFlow.IDLE
        saveEchoActive = false
        synchronized(echoRx) { echoRx.clear() }
        textSendingLine = false
        textTimeout?.let { uiHandler.removeCallbacks(it) }
        ioManager?.stop()
        ioManager = null
        try { port?.close() } catch (_: IOException) {}
        port = null
        connectButton.text = "Connect"
        if (::statusLamp.isInitialized) statusLamp.setBackgroundResource(R.drawable.lamp_off)
    }

    // ---- serial I/O ----

    override fun onNewData(data: ByteArray) {
        if (captureState == Capture.IDLE) {
            // Screen frames are lifted out of the stream first;
            // everything else reaches the console unchanged.
            val rest = extractScreenFrames(data)
            if (saveEchoActive) {
                synchronized(echoRx) {
                    rest.forEach { echoRx.addLast(it) }
                    @Suppress("PLATFORM_CLASS_MAPPED_TO_KOTLIN")
                    (echoRx as Object).notifyAll()
                }
            }
            if (rest.isEmpty()) return
            val text = String(rest, Charsets.UTF_8)
            runOnUiThread { appendConsole(text) }
            if (sendState != SendFlow.IDLE) scanSendFlow(text)
            if (textState != TextFlow.IDLE) scanTextFlow(text)
        } else {
            handleCaptureData(data)
        }
    }

    // ---- live world fetch ----

    private fun startWorldFetch() {
        seekBuf.clear()
        captureBuf = null
        captureFilled = 0
        captureState = Capture.SEEKING
        appendConsole("\n[fetching world from board…]\n")
        writeBytes("(dump)\n".toByteArray())
        captureTimeout?.let { uiHandler.removeCallbacks(it) }
        val timeout = Runnable {
            if (captureState != Capture.IDLE) {
                captureState = Capture.IDLE
                appendConsole("[world fetch timed out]\n")
            }
        }
        captureTimeout = timeout
        uiHandler.postDelayed(timeout, 20_000)
    }

    private fun handleCaptureData(data: ByteArray) {
        if (captureState == Capture.SEEKING) {
            for (b in data) seekBuf.add(b)
            val buf = ByteArray(seekBuf.size) { seekBuf[it] }
            val marker = "WORLD-BEGIN ".toByteArray(Charsets.US_ASCII)
            val mi = indexOf(buf, marker)
            if (mi < 0) {
                // No marker yet: show text, keep a tail for a marker
                // split across chunks.
                val keep = marker.size - 1
                if (buf.size > keep) {
                    val flush = buf.copyOfRange(0, buf.size - keep)
                    runOnUiThread {
                        appendConsole(String(flush, Charsets.UTF_8))
                    }
                    seekBuf.clear()
                    for (k in buf.size - keep until buf.size) seekBuf.add(buf[k])
                }
                return
            }
            val nl = indexOfByte(buf, '\n'.code.toByte(), mi)
            if (nl < 0) return // marker line not complete yet
            val line = String(buf, mi, nl - mi, Charsets.US_ASCII)
            val total = line.removePrefix("WORLD-BEGIN ").trim().toIntOrNull()
            // The text before the marker and the marker line itself
            // belong in the console; the binary starts after the \n.
            val textPart = buf.copyOfRange(0, nl + 1)
            runOnUiThread { appendConsole(String(textPart, Charsets.UTF_8)) }
            seekBuf.clear()
            if (total == null || total <= 0 || total > 1_000_000) {
                captureState = Capture.IDLE
                runOnUiThread { appendConsole("[world fetch: bad size]\n") }
                return
            }
            captureBuf = ByteArray(total)
            captureFilled = 0
            captureState = Capture.RECEIVING
            // Remaining bytes in this chunk are the start of the image.
            feedCapture(buf.copyOfRange(nl + 1, buf.size))
            return
        }
        if (captureState == Capture.RECEIVING) {
            feedCapture(data)
        }
    }

    private fun feedCapture(bytes: ByteArray) {
        val buf = captureBuf ?: return
        var i = 0
        while (i < bytes.size && captureFilled < buf.size) {
            buf[captureFilled++] = bytes[i++]
        }
        if (captureFilled >= buf.size) {
            captureState = Capture.IDLE
            captureTimeout?.let { uiHandler.removeCallbacks(it) }
            WorldInbox.latest = buf
            val leftover = bytes.copyOfRange(i, bytes.size)
            runOnUiThread {
                appendConsole("[world received: ${buf.size} bytes]\n")
                if (leftover.isNotEmpty()) {
                    appendConsole(String(leftover, Charsets.UTF_8))
                }
                startActivity(Intent(this, WorldActivity::class.java))
            }
        }
    }

    private fun indexOf(haystack: ByteArray, needle: ByteArray, from: Int = 0): Int {
        if (needle.isEmpty() || haystack.size < needle.size) return -1
        for (i in from..haystack.size - needle.size) {
            var ok = true
            for (j in needle.indices) {
                if (haystack[i + j] != needle[j]) { ok = false; break }
            }
            if (ok) return i
        }
        return -1
    }

    private fun indexOfByte(haystack: ByteArray, b: Byte, from: Int): Int {
        for (i in from until haystack.size) if (haystack[i] == b) return i
        return -1
    }

    // ---- file send (Lisp SD writer driver) ----

    private fun name83Of(displayName: String): List<Int> {
        val upper = displayName.uppercase()
        val dot = upper.lastIndexOf('.')
        val base = if (dot > 0) upper.substring(0, dot) else upper
        val ext = if (dot > 0) upper.substring(dot + 1) else ""
        fun clean(s: String) = s.map { c -> if (c in 'A'..'Z' || c in '0'..'9') c else '_' }
        val b = clean(base).take(8).joinToString("").padEnd(8, ' ')
        val e = clean(ext).take(3).joinToString("").padEnd(3, ' ')
        return (b + e).map { it.code }
    }

    private fun startFileSend(displayName: String, bytes: ByteArray) {
        if (port == null) {
            setStatus("Not connected")
            return
        }
        if (captureState != Capture.IDLE) {
            setStatus("World fetch is running")
            return
        }
        if (bytes.size > MAX_SEND_BYTES) {
            setStatus("File too large: ${bytes.size} bytes (max $MAX_SEND_BYTES)")
            return
        }
        sendPayload = bytes
        sendDisplayName = displayName
        sendName83 = name83Of(displayName)
        sendStep = 1
        sendOffset = 0
        rxScan.setLength(0)
        sendState = SendFlow.LOAD_DRIVER
        val shown = sendName83.map { it.toChar() }.joinToString("")
        appendConsole("\n[sending $displayName (${bytes.size} bytes) as $shown...]\n")
        writeBytes("(load SDW1.LSP)\n".toByteArray())
        armSendTimeout(20_000)
    }

    private fun armSendTimeout(ms: Long) {
        sendTimeout?.let { uiHandler.removeCallbacks(it) }
        val r = Runnable {
            if (sendState != SendFlow.IDLE) failSend("File send timed out")
        }
        sendTimeout = r
        uiHandler.postDelayed(r, ms)
    }

    private fun failSend(msg: String) {
        sendState = SendFlow.IDLE
        sendTimeout?.let { uiHandler.removeCallbacks(it) }
        runOnUiThread {
            appendConsole("[$msg]\n")
            setStatus(msg)
        }
    }

    private val streamChunk = object : Runnable {
        override fun run() {
            if (sendState != SendFlow.STREAM) return
            val payload = sendPayload ?: return
            // Small, widely spaced chunks: the receiving side is an
            // interpreted per-byte loop behind a 1-byte UART holding
            // register, and a GC pause on the board eats full-speed
            // bytes. This pacing keeps small files safe; large ones
            // remain best-effort (the world-save path is the robust
            // route for big payloads).
            val end = minOf(sendOffset + 32, payload.size)
            writeBytes(payload.copyOfRange(sendOffset, end))
            sendOffset = end
            if (sendOffset < payload.size) {
                uiHandler.postDelayed(this, 40)
            } else {
                sendState = SendFlow.WAIT_DONE
                armSendTimeout(30_000)
                // The result prompt may already sit in rxScan (the
                // board can answer before this runnable runs); do
                // not clear the buffer here, re-check it as-is.
                scanSendFlow("")
            }
        }
    }

    private fun scanSendFlow(text: String) {
        rxScan.append(text)
        if (rxScan.length > 512) rxScan.delete(0, rxScan.length - 512)
        when (sendState) {
            SendFlow.LOAD_DRIVER -> {
                if (!rxScan.contains("> ")) return
                rxScan.setLength(0)
                if (sendStep < 6) {
                    sendStep++
                    writeBytes("(load SDW$sendStep.LSP)\n".toByteArray())
                    armSendTimeout(20_000)
                } else {
                    val payload = sendPayload ?: return
                    val codes = sendName83.joinToString(" ")
                    sendState = SendFlow.WAIT_READY
                    writeBytes("(recv-file (quote ($codes)) ${payload.size})\n".toByteArray())
                    armSendTimeout(30_000)
                }
            }
            SendFlow.WAIT_READY -> {
                if (!rxScan.contains("STORE-READY")) return
                rxScan.setLength(0)
                sendState = SendFlow.STREAM
                sendTimeout?.let { uiHandler.removeCallbacks(it) }
                uiHandler.post(streamChunk)
            }
            SendFlow.WAIT_DONE -> {
                if (!rxScan.contains("> ")) return
                val size = sendPayload?.size ?: 0
                sendState = SendFlow.IDLE
                sendTimeout?.let { uiHandler.removeCallbacks(it) }
                runOnUiThread {
                    appendConsole("[sent $sendDisplayName: $size bytes stored on card]\n")
                    setStatus("Sent $sendDisplayName ($size bytes)")
                }
            }
            else -> {}
        }
    }

    // ---- text send (REPL input stream; the bootstrap path) ----

    private fun startTextSend(displayName: String, bytes: ByteArray) {
        if (port == null) {
            setStatus("Not connected")
            return
        }
        if (captureState != Capture.IDLE) {
            setStatus("World fetch is running")
            return
        }
        val lines = String(bytes, Charsets.UTF_8)
            .split('\n')
            .map { it.trimEnd('\r') }
            .filter { it.isNotEmpty() }
        if (lines.isEmpty()) {
            setStatus("Text file is empty")
            return
        }
        textLines = lines
        textName = displayName
        textIndex = 0
        textSendingLine = false
        textCharIdx = 0
        textRx.setLength(0)
        textState = TextFlow.SENDING
        appendConsole("\n[sending text $displayName: ${lines.size} lines...]\n")
        setStatus("Text: 0/${lines.size} lines ($displayName)")
        // A sacrificial newline: the board answers with a fresh
        // prompt, which starts the prompt-driven pump below. The
        // board must be sitting at the REPL prompt (not the boot
        // menu) for this to land as definitions.
        writeBytes("\n".toByteArray())
        armTextTimeout(30_000)
    }

    private fun armTextTimeout(ms: Long) {
        textTimeout?.let { uiHandler.removeCallbacks(it) }
        val r = Runnable {
            if (textState != TextFlow.IDLE) failText("Text send timed out")
        }
        textTimeout = r
        uiHandler.postDelayed(r, ms)
    }

    private fun failText(msg: String) {
        textState = TextFlow.IDLE
        saveEchoActive = false
        synchronized(echoRx) { echoRx.clear() }
        textSendingLine = false
        textTimeout?.let { uiHandler.removeCallbacks(it) }
        runOnUiThread {
            appendConsole("[$msg]\n")
            setStatus(msg)
        }
    }

    // Writes the current line in small paced chunks (see the note
    // at textSendingLine), then hands control back to scanTextFlow
    // to wait for the prompt that follows the line.
    private val textPump = object : Runnable {
        override fun run() {
            if (textState != TextFlow.SENDING || !textSendingLine) return
            val lines = textLines ?: return
            val line = lines[textIndex]
            val end = minOf(textCharIdx + TEXT_CHUNK_BYTES, line.length)
            writeBytes(line.substring(textCharIdx, end).toByteArray())
            textCharIdx = end
            if (textCharIdx < line.length) {
                uiHandler.postDelayed(this, TEXT_CHUNK_MS)
            } else {
                writeBytes("\n".toByteArray())
                textSendingLine = false
                textIndex++
                val n = textIndex
                val total = lines.size
                val nm = textName
                runOnUiThread { setStatus("Text: $n/$total lines ($nm)") }
                armTextTimeout(30_000)
            }
        }
    }

    private fun scanTextFlow(text: String) {
        textRx.append(text)
        if (textRx.length > 512) textRx.delete(0, textRx.length - 512)
        if (textState != TextFlow.SENDING) return
        if (textSendingLine) return
        // A prompt means the board has consumed everything sent so
        // far: "> " at a form boundary, "... " inside a form.
        if (!textRx.contains("> ") && !textRx.contains("... ")) return
        textRx.setLength(0)
        val lines = textLines ?: return
        if (textIndex < lines.size) {
            textSendingLine = true
            textCharIdx = 0
            uiHandler.post(textPump)
        } else {
            textState = TextFlow.IDLE
            textTimeout?.let { uiHandler.removeCallbacks(it) }
            runOnUiThread {
                appendConsole("[text sent: $textName, ${lines.size} lines]\n")
                setStatus("Text sent: $textName (${lines.size} lines)")
            }
        }
    }

    override fun onRunError(e: Exception) {
        runOnUiThread {
            appendConsole("\n[serial error: ${e.message}]\n")
            disconnect()
            setStatus("Disconnected (serial error)")
        }
    }

    private fun sendInput() {
        val text = inputField.text.toString()
        if (text.isEmpty()) return
        if (port == null) {
            setStatus("Not connected")
            return
        }
        // Paced like Send text: a full-speed burst from the input
        // box loses bytes the same way (a dropped char inside
        // "delete-file" reads as an unbound variable).
        writePaced((text + "\n").toByteArray())
        inputField.text.clear()
    }

    // One-byte-at-a-time queue for hand-typed commands (same
    // spacing as the Send text pump).
    private val pacedQueue = ArrayDeque<Byte>()
    private var pacerRunning = false

    private val sendPacer = object : Runnable {
        override fun run() {
            val b = synchronized(pacedQueue) {
                if (pacedQueue.isEmpty()) null else pacedQueue.removeFirst()
            }
            if (b == null) {
                pacerRunning = false
                return
            }
            writeBytes(byteArrayOf(b))
            uiHandler.postDelayed(this, TEXT_CHUNK_MS)
        }
    }

    private fun writePaced(data: ByteArray) {
        synchronized(pacedQueue) { data.forEach { pacedQueue.addLast(it) } }
        if (!pacerRunning) {
            pacerRunning = true
            uiHandler.post(sendPacer)
        }
    }

    private fun writeBytes(bytes: ByteArray): Boolean {
        val p = port
        if (p == null) {
            setStatus("Not connected")
            return false
        }
        return try {
            p.write(bytes, WRITE_TIMEOUT_MS)
            true
        } catch (e: IOException) {
            setStatus("Write failed: ${e.message}")
            false
        }
    }

    // ---- v0.9: SECD monitor commands ----
    //
    // The resident monitor takes one parenthesised command per
    // line: (ls) (run NAME) (save NAME) (rm NAME) (cat NAME)
    // (cp SRC DST) (mv SRC DST) (free) (help). Simple commands go
    // through the same pacer as hand-typed input. For (save NAME)
    // the monitor echoes every character while collecting the
    // program body (echo flow control), so the body is sent one
    // character at a time, waiting for its echo; if an echo does
    // not come back in time the rest falls back to plain pacing.

    private fun monCommand(cmd: String) {
        if (port == null) {
            setStatus("Not connected")
            return
        }
        writePaced((cmd + "\n").toByteArray())
    }

    private fun monNameCommand(verb: String) {
        val name = monNameField.text.toString().trim()
        if (name.isEmpty()) {
            setStatus("Enter a name first")
            return
        }
        monCommand("($verb $name)")
    }

    private fun monPairCommand(verb: String) {
        val src = monNameField.text.toString().trim()
        val dst = monDstField.text.toString().trim()
        if (src.isEmpty() || dst.isEmpty()) {
            setStatus("Enter source and destination names")
            return
        }
        monCommand("($verb $src $dst)")
    }

    private fun startMonitorSave() {
        if (port == null) {
            setStatus("Not connected")
            return
        }
        if (saveEchoActive || sendState != SendFlow.IDLE ||
            textState != TextFlow.IDLE || captureState != Capture.IDLE
        ) {
            setStatus("Another transfer is running")
            return
        }
        val name = monNameField.text.toString().trim()
        val body = monBodyField.text.toString()
        if (name.isEmpty()) {
            setStatus("Enter a name first")
            return
        }
        if (body.isBlank()) {
            setStatus("Enter a program body first")
            return
        }
        val payload = (body + "\n*eof*\n").toByteArray(Charsets.UTF_8)
        appendConsole("\n[monitor save $name: ${payload.size} bytes, echo flow control]\n")
        setStatus("Saving $name to monitor...")
        saveEchoActive = true
        synchronized(echoRx) { echoRx.clear() }
        Thread {
            // The command line itself is not echoed (echo starts
            // when body collection begins), so pace it plainly and
            // give the monitor a moment to enter collect mode.
            for (b in "(save $name)\n".toByteArray()) {
                if (!writeBytes(byteArrayOf(b))) break
                Thread.sleep(TEXT_CHUNK_MS)
            }
            Thread.sleep(700)
            var i = 0
            var fellBack = false
            while (i < payload.size && saveEchoActive) {
                val b = payload[i]
                if (!writeBytes(byteArrayOf(b))) break
                if (waitEcho(b, 5_000)) {
                    i++
                } else {
                    fellBack = true
                    break
                }
            }
            val sent = i
            saveEchoActive = false
            if (fellBack && sent < payload.size) {
                writePaced(payload.copyOfRange(sent, payload.size))
                runOnUiThread {
                    appendConsole(
                        "[monitor save: echo timed out at $sent/${payload.size}, " +
                            "rest sent paced]\n"
                    )
                    setStatus("Save echo timed out; sent rest paced")
                }
            } else if (sent >= payload.size) {
                runOnUiThread {
                    appendConsole("[monitor save sent: $name, waiting for size reply]\n")
                    setStatus("Save sent: $name")
                }
            }
        }.start()
    }

    // Wait until the monitor echoes byte b back. Other bytes
    // (prompt leftovers) are discarded. Returns false on timeout.
    private fun waitEcho(b: Byte, timeoutMs: Long): Boolean {
        val deadline = System.currentTimeMillis() + timeoutMs
        synchronized(echoRx) {
            while (true) {
                while (echoRx.isNotEmpty()) {
                    if (echoRx.removeFirst() == b) return true
                }
                val left = deadline - System.currentTimeMillis()
                if (left <= 0 || !saveEchoActive) return false
                try {
                    @Suppress("PLATFORM_CLASS_MAPPED_TO_KOTLIN")
                    (echoRx as Object).wait(left)
                } catch (_: InterruptedException) {
                    return false
                }
            }
        }
    }

    // ---- v0.8: tool launcher ----

    private fun selectTool(tool: Tool) {
        currentTool = tool
        for ((t, panel) in toolPanels) {
            panel.visibility =
                if (t == tool) android.view.View.VISIBLE else android.view.View.GONE
        }
        val accent = android.content.res.ColorStateList.valueOf(getColor(R.color.accent))
        val plain = android.content.res.ColorStateList.valueOf(getColor(R.color.key_bg))
        for ((t, button) in toolButtons) {
            if (t == tool) {
                button.backgroundTintList = accent
                button.setTextColor(getColor(R.color.accent_text))
            } else {
                button.backgroundTintList = plain
                button.setTextColor(getColor(R.color.text_cream))
            }
        }
    }

    // ---- v0.8: keyboard direct mode ----
    //
    // While the toggle is ON and the port is open, hardware key
    // events (USB / Bluetooth keyboard) bypass the UI and go
    // straight to the board through the same one-byte-at-a-time
    // pacer as hand-typed input: printable chars as-is (digits
    // included, so the boot menu works), ENTER as CR, DEL as
    // backspace. When OFF — or disconnected — events fall through
    // to the normal framework handling, exactly as before v0.8.

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (keyboardMode && port != null && event.action == KeyEvent.ACTION_DOWN) {
            val b = hardwareKeyByte(event)
            if (b != null) {
                writePaced(byteArrayOf(b))
                return true
            }
        }
        return super.dispatchKeyEvent(event)
    }

    private fun hardwareKeyByte(event: KeyEvent): Byte? {
        when (event.keyCode) {
            KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER ->
                return '\r'.code.toByte()
            KeyEvent.KEYCODE_DEL -> return 0x08.toByte()
        }
        if (event.isCtrlPressed || event.isAltPressed || event.isMetaPressed) return null
        val u = event.unicodeChar
        return if (u in 32..126) u.toByte() else null
    }

    // ---- v0.8: screen receiver (SCREEN-PROTOCOL.md v1) ----
    //
    // A frame is "#SCR# <cols> <rows>", then per row a hex line of
    // char codes and a hex line of attribute bytes, then "#END#".
    // Frames are removed from the console stream; the bytes around
    // them pass through untouched. Only a tail that is a proper
    // prefix of the begin marker is ever held back, so REPL
    // prompts ("> ") are never delayed waiting for more input.

    private fun extractScreenFrames(data: ByteArray): ByteArray {
        for (b in data) scrBuf.add(b)
        val out = mutableListOf<Byte>()
        val begin = SCR_BEGIN.toByteArray(Charsets.US_ASCII)
        val end = SCR_END.toByteArray(Charsets.US_ASCII)
        while (true) {
            val buf = ByteArray(scrBuf.size) { scrBuf[it] }
            val bi = indexOf(buf, begin)
            if (bi < 0) {
                var hold = 0
                for (k in 1 until begin.size) {
                    if (buf.size < k) break
                    var ok = true
                    for (j in 0 until k) {
                        if (buf[buf.size - k + j] != begin[j]) { ok = false; break }
                    }
                    if (ok) hold = k
                }
                val release = buf.size - hold
                for (k in 0 until release) out.add(buf[k])
                scrBuf.clear()
                for (k in release until buf.size) scrBuf.add(buf[k])
                break
            }
            val ei = indexOf(buf, end, bi + begin.size)
            if (ei < 0) {
                // Frame started but has not fully arrived: release
                // what precedes it and wait for the rest.
                for (k in 0 until bi) out.add(buf[k])
                scrBuf.clear()
                for (k in bi until buf.size) scrBuf.add(buf[k])
                if (scrBuf.size > SCR_MAX_FRAME_BYTES) {
                    // A marker lookalike that never completes: hand
                    // it to the console rather than buffering forever.
                    for (b in scrBuf) out.add(b)
                    scrBuf.clear()
                }
                break
            }
            for (k in 0 until bi) out.add(buf[k])
            val frameText = String(buf, bi, ei + end.size - bi, Charsets.US_ASCII)
            parseScreenFrame(frameText)
            var rest = ei + end.size
            if (rest < buf.size && buf[rest] == '\n'.code.toByte()) rest++
            scrBuf.clear()
            for (k in rest until buf.size) scrBuf.add(buf[k])
        }
        return ByteArray(out.size) { out[it] }
    }

    private fun parseScreenFrame(frameText: String) {
        val lines = frameText.split('\n').map { it.trimEnd('\r') }
        if (lines.isEmpty()) return
        val head = lines[0].split(' ').filter { it.isNotEmpty() }
        if (head.size < 3 || head[0] != SCR_BEGIN) return
        val cols = head[1].toIntOrNull() ?: return
        val rows = head[2].toIntOrNull() ?: return
        if (cols <= 0 || rows <= 0 || cols > 200 || rows > 60) return
        if (lines.size < 1 + 2 * rows) return
        val newChars = Array(rows) { CharArray(cols) { ' ' } }
        val newRev = Array(rows) { BooleanArray(cols) }
        for (r in 0 until rows) {
            val charLine = lines[1 + 2 * r]
            val attrLine = lines[2 + 2 * r]
            if (charLine.length < cols * 2 || attrLine.length < cols * 2) return
            for (c in 0 until cols) {
                val code = hexByte(charLine, c * 2) ?: return
                val attr = hexByte(attrLine, c * 2) ?: return
                newChars[r][c] = if (code in 32..126) code.toChar() else ' '
                newRev[r][c] = (attr and 1) != 0
            }
        }
        scrCols = cols
        scrRows = rows
        scrChars = newChars
        scrRev = newRev
        runOnUiThread {
            renderScreen()
            // A frame means a screen app is talking: show it.
            if (currentTool != Tool.SCREEN) selectTool(Tool.SCREEN)
        }
    }

    private fun hexByte(s: String, at: Int): Int? {
        val hi = Character.digit(s[at], 16)
        val lo = Character.digit(s[at + 1], 16)
        if (hi < 0 || lo < 0) return null
        return hi * 16 + lo
    }

    private fun renderScreen() {
        if (!::screenText.isInitialized) return
        val fg = getColor(R.color.console_text)
        val bg = getColor(R.color.console_bg)
        val text = StringBuilder()
        for (r in 0 until scrRows) {
            if (r > 0) text.append('\n')
            text.append(String(scrChars[r]))
        }
        val span = SpannableString(text.toString())
        for (r in 0 until scrRows) {
            for (c in 0 until scrCols) {
                if (scrRev[r][c]) {
                    val start = r * (scrCols + 1) + c
                    span.setSpan(
                        BackgroundColorSpan(fg), start, start + 1,
                        Spannable.SPAN_EXCLUSIVE_EXCLUSIVE
                    )
                    span.setSpan(
                        ForegroundColorSpan(bg), start, start + 1,
                        Spannable.SPAN_EXCLUSIVE_EXCLUSIVE
                    )
                }
            }
        }
        screenText.text = span
    }

    // ---- UI helpers ----

    private fun appendConsole(text: String) {
        val current = consoleText.text.toString()
        var next = current + text
        if (next.length > MAX_CONSOLE_CHARS) {
            next = next.substring(next.length - MAX_CONSOLE_CHARS)
        }
        consoleText.text = next
        consoleScroll.post { consoleScroll.fullScroll(ScrollView.FOCUS_DOWN) }
    }

    private fun setStatus(text: String) {
        statusText.text = text
    }

    @Suppress("DEPRECATION")
    private inline fun <reified T : android.os.Parcelable> Intent.parcelableExtra(name: String): T? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            getParcelableExtra(name, T::class.java)
        } else {
            getParcelableExtra(name) as? T
        }
}
