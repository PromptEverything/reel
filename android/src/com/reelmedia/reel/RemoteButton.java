package com.reelmedia.reel;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Shader;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import static com.reelmedia.reel.ReelUi.*;

/**
 * One button of the phone remote. Icons are drawn as vector paths so they look the same at
 * every screen density and do not depend on the phone's emoji font.
 * Held buttons repeat. The scrollable direction pad briefly waits for a possible drag.
 */
final class RemoteButton extends View {
    enum Icon { POWER, HOME, BACK, OPTIONS, GEAR, UP, DOWN, LEFT, RIGHT, OK, PLAY, PAUSE, PLAY_PAUSE, REWIND, FAST_FORWARD,
        VOLUME_UP, VOLUME_DOWN, MUTE, KEYBOARD, SEARCH, CLOSE, ADD, REMOTE, BACKSPACE, ENTER, HELP, WIFI, CHECK, APPS, DOWNLOAD }

    enum Shape { CIRCLE, PILL, FLAT }

    static final int POWER_RED = 0xffff9388;

    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG), stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF box = new RectF();
    private final Handler repeater = new Handler(Looper.getMainLooper());
    private final Shape shape;
    private Icon icon;
    private ReelIcon symbol;
    private int iconColor = WHITE, fillColor = PANEL;
    private LinearGradient face;
    private Runnable action;
    private int repeatEvery;
    private boolean touching, pending;
    private final Runnable firstPress = () -> {
        pending = false;
        if (touching && isEnabled()) fire(true);
    };
    private final Runnable repeat = new Runnable() {
        @Override public void run() {
            if (!touching || !isEnabled() || action == null) return;
            action.run();
            performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
            repeater.postDelayed(this, repeatEvery);
        }
    };

    RemoteButton(Context context, Icon icon, Shape shape, String description) {
        super(context);
        this.shape = shape;
        setIcon(icon, description);
        setClickable(true);
        setFocusable(true);
        setHapticFeedbackEnabled(true);
        stroke.setStyle(Paint.Style.STROKE);
        setDefaultFocusHighlightEnabled(false);
    }

    RemoteButton onPress(Runnable action) {
        this.action = action;
        return this;
    }

    /** Holding the button repeats it every this many milliseconds (after a short pause), or 0 for no repeat. */
    RemoteButton repeating(int every) {
        repeatEvery = every;
        return this;
    }

    RemoteButton colors(int icon, int fill) {
        iconColor = icon;
        fillColor = fill;
        updateFace();
        invalidate();
        return this;
    }

    void setIcon(Icon value, String description) {
        if (icon != value) {
            icon = value;
            symbol = new ReelIcon(getContext(), icon, WHITE, 24);
        }
        setContentDescription(description);
        invalidate();
    }

    @Override public CharSequence getAccessibilityClassName() {
        return android.widget.Button.class.getName();
    }

    private void fire(boolean haptic) {
        if (action == null) return;
        if (haptic) performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
        action.run();
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        if (!isEnabled()) return false;
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                beginTouch(false);
                return true;
            case MotionEvent.ACTION_MOVE:
                if (event.getX() < -getWidth() * 0.25f || event.getY() < -getHeight() * 0.25f
                        || event.getX() > getWidth() * 1.25f || event.getY() > getHeight() * 1.25f) endTouch(false);
                return true;
            case MotionEvent.ACTION_UP:
                endTouch(true);
                return true;
            case MotionEvent.ACTION_CANCEL:
                endTouch(false);
                return true;
            default:
                return true;
        }
    }

    void beginTouch(boolean waitForScroll) {
        touching = true;
        setPressed(true);
        pending = waitForScroll;
        if (waitForScroll) repeater.postDelayed(firstPress, ViewConfiguration.getTapTimeout());
        else fire(true);
        if (touching && repeatEvery > 0) repeater.postDelayed(repeat, 420);
    }

    void endTouch(boolean click) {
        boolean activate = touching && click && isEnabled();
        touching = false;
        setPressed(false);
        repeater.removeCallbacks(firstPress);
        repeater.removeCallbacks(repeat);
        if (activate) {
            if (pending) fire(true); // Short tap released before the scroll timeout.
            super.performClick();   // Announce the click without sending a second command.
        }
        pending = false;
    }

    /** TalkBack and keyboards activate directly, independent of any previous touch. */
    @Override public boolean performClick() {
        boolean handled = super.performClick();
        if (isEnabled()) fire(false);
        return handled || action != null;
    }

    // A call, dialog or hidden remote can interrupt a hold without delivering ACTION_CANCEL.
    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (!focused && touching) endTouch(false);
    }

    @Override protected void onVisibilityChanged(View changed, int visibility) {
        super.onVisibilityChanged(changed, visibility);
        if (visibility != VISIBLE && touching) endTouch(false);
    }

    @Override protected void onDetachedFromWindow() {
        endTouch(false);
        super.onDetachedFromWindow();
    }

    @Override protected void drawableStateChanged() {
        super.drawableStateChanged();
        invalidate();
    }

    @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) {
        super.onSizeChanged(w, h, oldW, oldH);
        updateFace();
    }

    private void updateFace() {
        if (getHeight() == 0 || shape == Shape.FLAT) return;
        int highlight = fillColor == GOLD ? 0xfff6d496 : 0xff242b35;
        face = new LinearGradient(0, 0, 0, getHeight(), highlight, fillColor, Shader.TileMode.CLAMP);
    }

    @Override protected void onDraw(Canvas canvas) {
        float w = getWidth(), h = getHeight(), d = getResources().getDisplayMetrics().density;
        boolean pressed = isPressed(), focused = isFocused(), gold = fillColor == GOLD;
        int opacity = isEnabled() ? 255 : 115;
        fill.setShader(pressed ? null : face);
        fill.setColor(pressed ? (gold ? 0xffd59e49 : 0xff373f49) : fillColor);
        fill.setAlpha(opacity);
        stroke.setStrokeWidth(Math.max(1f, d * (focused ? 2f : 1f)));
        int rim = gold ? 0xfff6d496 : EDGE;
        if (pressed || focused) rim = gold ? FOCUS_ON_GOLD : GOLD;
        stroke.setColor(rim);
        if (shape == Shape.PILL) {
            box.set(d, d, w - d, h - d);
            float radius = Math.min(17 * d, box.height() / 2f);
            canvas.drawRoundRect(box, radius, radius, fill);
            canvas.drawRoundRect(box, radius, radius, stroke);
        } else if (shape == Shape.CIRCLE || pressed || focused) {
            float r = Math.min(w, h) / 2f - (shape == Shape.FLAT ? 4 * d : d);
            canvas.drawCircle(w / 2f, h / 2f, r, fill);
            canvas.drawCircle(w / 2f, h / 2f, r, stroke);
        }
        float s = Math.min(w, h) * (shape == Shape.FLAT || shape == Shape.PILL ? .5f : .46f);
        int ink = (pressed || focused) && shape == Shape.FLAT ? GOLD : iconColor;
        symbol.drawAt(canvas, (w - s) / 2f, (h - s) / 2f, s, ink, opacity);
    }
}
