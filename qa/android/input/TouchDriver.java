package dev.tacto.qa;

import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;

/** Android input fixture installed only in the disposable AVD. Uses the public test API. */
public final class TouchDriver extends Instrumentation {
    private UiAutomation automation;
    private long downAt;
    private float lastX, lastY;

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        start();
    }

    private void send(int action, float x, float y) {
        long now = SystemClock.uptimeMillis();
        if (action == MotionEvent.ACTION_DOWN) downAt = now;
        MotionEvent event = MotionEvent.obtain(downAt, now, action, x, y,
                action == MotionEvent.ACTION_UP ? 0f : 1f, 1f, 0, 1f, 1f, 0, 0);
        event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        try {
            if (!automation.injectInputEvent(event, true)) throw new IllegalStateException("Android rejected touch");
        } finally {
            event.recycle();
        }
        lastX = x;
        lastY = y;
    }

    private void move(float x, float y) {
        float startX = lastX, startY = lastY;
        // Android can resample moving pointers to the display frame time. Bring the
        // finger to rest, so the last extrapolated coordinate is the held endpoint.
        final int samples = 12;
        for (int sample = 1; sample <= samples; sample++) {
            SystemClock.sleep(16);
            float remaining = (samples - sample) / (float) samples;
            float fraction = 1f - remaining * remaining * remaining;
            send(MotionEvent.ACTION_MOVE, startX + (x - startX) * fraction, startY + (y - startY) * fraction);
        }
        for (int frame = 0; frame < 3; frame++) {
            SystemClock.sleep(24);
            send(MotionEvent.ACTION_MOVE, x, y);
        }
    }

    private void tap(float x, float y) {
        send(MotionEvent.ACTION_DOWN, x, y);
        SystemClock.sleep(45);
        send(MotionEvent.ACTION_UP, x, y);
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try (LocalServerSocket server = new LocalServerSocket("tacto_qa_touch")) {
            automation = getUiAutomation();
            try (LocalSocket socket = server.accept();
                 BufferedReader input = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
                 PrintWriter output = new PrintWriter(socket.getOutputStream(), true)) {
                output.println("READY");
                for (String command; (command = input.readLine()) != null;) {
                    if (command.equals("QUIT")) break;
                    String[] args = command.split(" ");
                    float x = Float.parseFloat(args[1]), y = Float.parseFloat(args[2]);
                    switch (args[0]) {
                        case "DOWN": send(MotionEvent.ACTION_DOWN, x, y); break;
                        case "MOVE": move(x, y); break;
                        case "UP": send(MotionEvent.ACTION_UP, x, y); break;
                        case "DOUBLE": tap(x, y); SystemClock.sleep(70); tap(x, y); break;
                        default: throw new IllegalArgumentException("Unknown event " + args[0]);
                    }
                    output.println("OK");
                }
            }
            finish(Activity.RESULT_OK, result);
        } catch (Exception error) {
            result.putString("error", error.toString());
            finish(Activity.RESULT_CANCELED, result);
        }
    }
}
