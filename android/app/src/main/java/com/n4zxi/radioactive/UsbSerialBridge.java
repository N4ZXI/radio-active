package com.n4zxi.radioactive;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.hardware.usb.UsbConstants;
import android.hardware.usb.UsbDevice;
import android.hardware.usb.UsbDeviceConnection;
import android.hardware.usb.UsbEndpoint;
import android.hardware.usb.UsbInterface;
import android.hardware.usb.UsbManager;
import android.os.Build;
import android.util.Base64;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Minimal USB-host serial bridge for the CH340/CH341 cable used by the
 * TIDRADIO TD-H3.  Android has no user-space tty for /dev/ttyUSB*, so this
 * class opens the USB interface directly and exposes simple Base64 read/write
 * methods to the Python driver through Chaquopy.
 *
 * The CH340 register sequence follows the public usb-serial-for-android
 * Ch34xSerialDriver implementation (LGPL-2.1).
 */
public class UsbSerialBridge {
    private static final String TAG = "RadioActiveUsb";
    private static final String ACTION_USB_PERMISSION = "com.n4zxi.radioactive.USB_PERMISSION";
    private static final int VENDOR_QINHENG = 0x1A86;
    private static final long CH340_BASE_BAUD = 1532620800L;

    private static volatile Activity sActivity;
    private static UsbDeviceConnection sConnection;
    private static UsbEndpoint sReadEndpoint;
    private static UsbEndpoint sWriteEndpoint;
    private static final ByteArrayOutputStream sReadBuffer = new ByteArrayOutputStream();
    private static int sReadLogCount = 0;
    private static int sWriteLogCount = 0;
    private static volatile String sLastError = "";

    private UsbSerialBridge() {
    }

    public static void setActivity(Activity activity) {
        sActivity = activity;
    }

    public static void clearActivity(Activity activity) {
        if (sActivity == activity) {
            sActivity = null;
        }
    }

    private static boolean isSupported(UsbDevice device) {
        if (device == null || device.getVendorId() != VENDOR_QINHENG) {
            return false;
        }
        int pid = device.getProductId();
        return pid == 0x7523 || pid == 0x5523;
    }

    private static UsbDevice findDevice(UsbManager manager) {
        if (manager == null) {
            return null;
        }
        for (UsbDevice device : manager.getDeviceList().values()) {
            if (isSupported(device)) {
                return device;
            }
        }
        return null;
    }

    private static UsbDevice attachedDevice() {
        Activity activity = sActivity;
        if (activity == null) {
            return null;
        }
        UsbManager manager = (UsbManager) activity.getSystemService(Context.USB_SERVICE);
        return findDevice(manager);
    }

    public static boolean hasDevice() {
        return attachedDevice() != null;
    }

    public static String deviceVidPid() {
        UsbDevice device = attachedDevice();
        if (device == null) {
            return "";
        }
        return String.format(Locale.US, "%04x:%04x", device.getVendorId(), device.getProductId());
    }

    public static String deviceLabel() {
        UsbDevice device = attachedDevice();
        if (device == null) {
            return "Android USB OTG (CH340/CH341)";
        }
        String chip = device.getProductId() == 0x5523 ? "CH341" : "CH340";
        return String.format(
                Locale.US,
                "Android USB OTG (%s %04x:%04x)",
                chip,
                device.getVendorId(),
                device.getProductId());
    }

    public static String lastError() {
        return sLastError;
    }

    /**
     * Open the attached cable and configure it for 8N1 serial.
     * Shows the Android USB permission dialog when needed.
     * Returns an empty string on success, or a user-facing error message.
     */
    public static synchronized String open(int baudRate) {
        closeInternal();
        sLastError = "";
        Activity activity = sActivity;
        if (activity == null) {
            return "USB bridge is not ready yet.";
        }
        UsbManager manager = (UsbManager) activity.getSystemService(Context.USB_SERVICE);
        if (manager == null) {
            return "This device does not support USB host mode.";
        }
        UsbDevice device = findDevice(manager);
        if (device == null) {
            return "No CH340/CH341 USB cable found. Connect the cable with a USB OTG adapter and turn the radio on.";
        }
        if (!manager.hasPermission(device)) {
            if (!requestPermission(activity, manager, device) || !manager.hasPermission(device)) {
                return "USB permission was not granted. Tap Detect Radio again and allow USB access.";
            }
        }

        UsbInterface targetInterface = null;
        UsbEndpoint readEndpoint = null;
        UsbEndpoint writeEndpoint = null;
        for (int i = 0; i < device.getInterfaceCount(); i++) {
            UsbInterface iface = device.getInterface(i);
            UsbEndpoint in = null;
            UsbEndpoint out = null;
            for (int j = 0; j < iface.getEndpointCount(); j++) {
                UsbEndpoint endpoint = iface.getEndpoint(j);
                if (endpoint.getType() != UsbConstants.USB_ENDPOINT_XFER_BULK) {
                    continue;
                }
                if (endpoint.getDirection() == UsbConstants.USB_DIR_IN) {
                    if (in == null) {
                        in = endpoint;
                    }
                } else if (out == null) {
                    out = endpoint;
                }
            }
            if (in != null && out != null) {
                targetInterface = iface;
                readEndpoint = in;
                writeEndpoint = out;
                break;
            }
        }
        if (targetInterface == null) {
            return "The USB cable has no bulk serial endpoints.";
        }

        UsbDeviceConnection connection = manager.openDevice(device);
        if (connection == null) {
            return "Could not open the USB cable. Unplug it, plug it in again, and retry.";
        }
        if (!connection.claimInterface(targetInterface, true)) {
            connection.close();
            return "Could not claim the USB serial interface.";
        }
        try {
            initialize(connection, baudRate);
        } catch (IOException exc) {
            sLastError = exc.getMessage() == null ? "CH340 setup failed" : exc.getMessage();
            Log.e(TAG, "CH340 setup failed", exc);
            try {
                connection.releaseInterface(targetInterface);
            } catch (Exception ignored) {
                // Nothing more to release.
            }
            connection.close();
            return "Could not configure the CH340 USB cable: " + sLastError;
        }

        sConnection = connection;
        sReadEndpoint = readEndpoint;
        sWriteEndpoint = writeEndpoint;
        sReadBuffer.reset();
        sReadLogCount = 0;
        sWriteLogCount = 0;
        Log.i(TAG, String.format(
                Locale.US,
                "CH340 open: baud=%d iface=%d readEP=0x%02x writeEP=0x%02x packet=%d",
                baudRate,
                targetInterface.getId(),
                readEndpoint.getAddress(),
                writeEndpoint.getAddress(),
                writeEndpoint.getMaxPacketSize()));
        return "";
    }

    private static boolean requestPermission(Activity activity, UsbManager manager, UsbDevice device) {
        final CountDownLatch latch = new CountDownLatch(1);
        final boolean[] granted = new boolean[]{false};
        final boolean[] registered = new boolean[]{false};
        final BroadcastReceiver receiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (!ACTION_USB_PERMISSION.equals(intent.getAction())) {
                    return;
                }
                UsbDevice extra = intent.getParcelableExtra(UsbManager.EXTRA_DEVICE);
                boolean ok = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false);
                if (extra == null || extra.getDeviceId() == device.getDeviceId()) {
                    granted[0] = ok;
                    latch.countDown();
                }
            }
        };

        activity.runOnUiThread(() -> {
            try {
                IntentFilter filter = new IntentFilter(ACTION_USB_PERMISSION);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    activity.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED);
                } else {
                    activity.registerReceiver(receiver, filter);
                }
                registered[0] = true;
            } catch (Exception exc) {
                Log.e(TAG, "Could not register USB permission receiver", exc);
                latch.countDown();
                return;
            }
            try {
                Intent intent = new Intent(ACTION_USB_PERMISSION);
                intent.setPackage(activity.getPackageName());
                int flags = PendingIntent.FLAG_UPDATE_CURRENT;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    flags |= PendingIntent.FLAG_MUTABLE;
                }
                PendingIntent pending = PendingIntent.getBroadcast(activity, 0, intent, flags);
                manager.requestPermission(device, pending);
            } catch (Exception exc) {
                Log.e(TAG, "Could not request USB permission", exc);
                latch.countDown();
            }
        });

        try {
            latch.await(30, TimeUnit.SECONDS);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
        if (registered[0]) {
            try {
                activity.unregisterReceiver(receiver);
            } catch (Exception ignored) {
                // Already unregistered.
            }
        }
        return granted[0];
    }

    private static void controlOut(
            UsbDeviceConnection connection, int request, int value, int index) throws IOException {
        int result = connection.controlTransfer(
                UsbConstants.USB_DIR_OUT | UsbConstants.USB_TYPE_VENDOR,
                request,
                value,
                index,
                null,
                0,
                2000);
        if (result < 0) {
            throw new IOException("CH340 control write 0x" + Integer.toHexString(request) + " failed");
        }
    }

    private static void controlIn(
            UsbDeviceConnection connection, int request, int value, int index, byte[] buffer)
            throws IOException {
        int result = connection.controlTransfer(
                UsbConstants.USB_DIR_IN | UsbConstants.USB_TYPE_VENDOR,
                request,
                value,
                index,
                buffer,
                buffer.length,
                2000);
        if (result < 0) {
            throw new IOException("CH340 control read 0x" + Integer.toHexString(request) + " failed");
        }
    }

    private static void setBaudRate(UsbDeviceConnection connection, int baudRate) throws IOException {
        if (baudRate <= 0) {
            throw new IOException("Invalid baud rate");
        }
        long factor = CH340_BASE_BAUD / baudRate;
        int divisor = 3;
        while (factor > 0xfff0L && divisor > 0) {
            factor >>= 3;
            divisor--;
        }
        if (factor > 0xfff0L) {
            throw new IOException("Unsupported baud rate " + baudRate);
        }
        factor = 0x10000L - factor;
        divisor |= 0x80;
        int val1 = (int) ((factor & 0xff00L) | divisor);
        int val2 = (int) (factor & 0xffL);
        controlOut(connection, 0x9a, 0x1312, val1);
        controlOut(connection, 0x9a, 0x0f2c, val2);
    }

    private static void initialize(UsbDeviceConnection connection, int baudRate) throws IOException {
        byte[] buffer = new byte[2];
        controlIn(connection, 0x5f, 0, 0, buffer);
        controlOut(connection, 0xa1, 0, 0);
        setBaudRate(connection, baudRate);
        controlIn(connection, 0x95, 0x2518, 0, buffer);
        // 8N1 with RX and TX enabled.
        controlOut(connection, 0x9a, 0x2518, 0x00c3);
        controlIn(connection, 0x95, 0x0706, 0, buffer);
        controlOut(connection, 0xa1, 0x501f, 0xd90a);
        setBaudRate(connection, baudRate);
        // Assert DTR and RTS, as pyserial does when it opens the port on Linux.
        controlOut(connection, 0xa4, 0xff9f, 0);
        controlIn(connection, 0x95, 0x0706, 0, buffer);
    }

    /**
     * Read up to maxBytes.  Returns Base64 text, or an empty string on timeout.
     *
     * USB always reads a full packet into an internal buffer, even when the
     * caller asks for one byte.  Asking the USB layer for less than a whole
     * packet can discard the rest of the radio's reply (for example the 8-byte
     * model ID that follows the handshake ACK).
     */
    public static synchronized String readBase64(int timeoutMs, int maxBytes) {
        if (sConnection == null || sReadEndpoint == null) {
            return "";
        }
        int size = Math.max(1, Math.min(maxBytes, 4096));
        int waitMs = Math.max(0, timeoutMs);
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(waitMs);
        byte[] packet = new byte[4096];
        try {
            while (true) {
                if (sReadBuffer.size() > 0) {
                    byte[] all = sReadBuffer.toByteArray();
                    int take = Math.min(size, all.length);
                    sReadBuffer.reset();
                    if (take < all.length) {
                        sReadBuffer.write(all, take, all.length - take);
                    }
                    return Base64.encodeToString(Arrays.copyOf(all, take), Base64.NO_WRAP);
                }
                int wait = 0;
                if (waitMs > 0) {
                    long remainingMs = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
                    if (remainingMs <= 0) {
                        return "";
                    }
                    wait = (int) Math.min(remainingMs, 250);
                }
                int count = sConnection.bulkTransfer(sReadEndpoint, packet, packet.length, wait);
                if (count > 0) {
                    sReadBuffer.write(packet, 0, count);
                    sReadLogCount++;
                    if (sReadLogCount <= 12) {
                        Log.i(TAG, "RX " + count + " bytes: " + hex(packet, count));
                    }
                    continue;
                }
                if (waitMs <= 0 || System.nanoTime() - deadline >= 0) {
                    return "";
                }
            }
        } catch (Exception exc) {
            sLastError = "USB read failed: " + exc.getMessage();
            Log.e(TAG, "USB read failed", exc);
            return "";
        }
    }

    /** Write Base64 data.  Returns the byte count, or -1 on failure. */
    public static synchronized int writeBase64(String data, int timeoutMs) {
        if (sConnection == null || sWriteEndpoint == null) {
            sLastError = "The USB cable is not open.";
            return -1;
        }
        byte[] bytes;
        try {
            bytes = Base64.decode(data, Base64.DEFAULT);
        } catch (Exception exc) {
            sLastError = "Invalid write data.";
            return -1;
        }
        int packetSize = Math.max(1, sWriteEndpoint.getMaxPacketSize());
        int offset = 0;
        sWriteLogCount++;
        if (sWriteLogCount <= 12) {
            Log.i(TAG, "TX " + bytes.length + " bytes: " + hex(bytes, bytes.length));
        }
        try {
            while (offset < bytes.length) {
                int chunk = Math.min(packetSize, bytes.length - offset);
                int sent = sConnection.bulkTransfer(
                        sWriteEndpoint, bytes, offset, chunk, Math.max(100, timeoutMs));
                if (sent <= 0) {
                    sLastError = "USB write timed out.";
                    Log.e(TAG, "USB write timed out at offset " + offset + "/" + bytes.length);
                    return -1;
                }
                offset += sent;
            }
            return offset;
        } catch (Exception exc) {
            sLastError = "USB write failed: " + exc.getMessage();
            Log.e(TAG, "USB write failed", exc);
            return -1;
        }
    }

    /** Discard bytes that are already waiting in the USB input buffer. */
    public static synchronized void flushInput() {
        if (sConnection == null || sReadEndpoint == null) {
            return;
        }
        int discarded = sReadBuffer.size();
        sReadBuffer.reset();
        byte[] buffer = new byte[4096];
        try {
            for (int i = 0; i < 32; i++) {
                int count = sConnection.bulkTransfer(sReadEndpoint, buffer, buffer.length, 2);
                if (count <= 0) {
                    break;
                }
                discarded += count;
            }
        } catch (Exception exc) {
            Log.w(TAG, "USB input flush failed", exc);
        }
        if (discarded > 0) {
            Log.i(TAG, "Flushed " + discarded + " stale USB byte(s)");
        }
    }

    public static synchronized void close() {
        closeInternal();
    }

    private static String hex(byte[] data, int length) {
        int count = Math.min(length, 64);
        StringBuilder builder = new StringBuilder(count * 2);
        for (int i = 0; i < count; i++) {
            builder.append(String.format(Locale.US, "%02x", data[i] & 0xff));
        }
        if (length > count) {
            builder.append("...");
        }
        return builder.toString();
    }

    private static void closeInternal() {
        UsbDeviceConnection connection = sConnection;
        if (connection != null) {
            Log.i(TAG, "CH340 close (RX calls=" + sReadLogCount + ", TX calls=" + sWriteLogCount + ")");
        }
        sConnection = null;
        sReadEndpoint = null;
        sWriteEndpoint = null;
        sReadBuffer.reset();
        if (connection != null) {
            try {
                connection.close();
            } catch (Exception exc) {
                Log.w(TAG, "Could not close the USB connection", exc);
            }
        }
    }
}
