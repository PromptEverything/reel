package com.reelmedia.reel;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.graphics.drawable.Drawable;

import com.reelmedia.reel.RemoteButton.Icon;

/** One set of scalable symbols for the remote, navigation and connection actions. */
final class ReelIcon extends Drawable {
    private final Paint glyph = new Paint(Paint.ANTI_ALIAS_FLAG), text = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();
    private final RectF box = new RectF();
    private final Icon icon;
    private final int color;
    private final int size;
    private int alpha = 255;

    ReelIcon(Context context, Icon icon, int color, int dp) {
        this.icon = icon;
        this.color = color;
        size = Math.round(dp * context.getResources().getDisplayMetrics().density);
        setBounds(0, 0, size, size);
        glyph.setStrokeCap(Paint.Cap.ROUND);
        glyph.setStrokeJoin(Paint.Join.ROUND);
        text.setTextAlign(Paint.Align.CENTER);
        text.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
    }

    @Override public int getIntrinsicWidth() { return size; }
    @Override public int getIntrinsicHeight() { return size; }
    @Override public int getOpacity() { return PixelFormat.TRANSLUCENT; }
    @Override public void setAlpha(int value) { alpha = value; invalidateSelf(); }
    @Override public void setColorFilter(ColorFilter filter) {
        glyph.setColorFilter(filter);
        text.setColorFilter(filter);
        invalidateSelf();
    }
    @Override public void draw(Canvas canvas) {
        drawAt(canvas, getBounds().left, getBounds().top, getBounds().width(), color, alpha);
    }

    void drawAt(Canvas c, float x, float y, float s, int ink, int opacity) {
        glyph.setColor(ink);
        glyph.setAlpha(opacity);
        glyph.setStyle(Paint.Style.STROKE);
        glyph.setStrokeWidth(Math.max(1f, s * 0.082f));
        path.reset();
        switch (icon) {
            case POWER:
                box.set(x + s * 0.16f, y + s * 0.18f, x + s * 0.84f, y + s * 0.86f);
                c.drawArc(box, -55, 290, false, glyph);
                c.drawLine(x + s * 0.5f, y + s * 0.08f, x + s * 0.5f, y + s * 0.48f, glyph);
                break;
            case HOME:
                line(x, y, s, 0.12f, 0.52f, 0.5f, 0.18f, 0.88f, 0.52f);
                line(x, y, s, 0.24f, 0.42f, 0.24f, 0.86f, 0.76f, 0.86f, 0.76f, 0.42f);
                c.drawPath(path, glyph);
                break;
            case BACK:
                path.moveTo(x + s * 0.4f, y + s * 0.18f);
                path.lineTo(x + s * 0.18f, y + s * 0.38f);
                path.lineTo(x + s * 0.4f, y + s * 0.58f);
                path.moveTo(x + s * 0.2f, y + s * 0.38f);
                path.lineTo(x + s * 0.6f, y + s * 0.38f);
                path.cubicTo(x + s * 0.92f, y + s * 0.38f, x + s * 0.92f, y + s * 0.84f, x + s * 0.6f, y + s * 0.84f);
                path.lineTo(x + s * 0.32f, y + s * 0.84f);
                c.drawPath(path, glyph);
                break;
            case OPTIONS:
                for (int i = 0; i < 3; i++) {
                    double a = Math.PI / 2 + i * Math.PI / 3;
                    float dx = (float) Math.cos(a) * s * 0.36f, dy = (float) Math.sin(a) * s * 0.36f;
                    c.drawLine(x + s / 2 - dx, y + s / 2 - dy, x + s / 2 + dx, y + s / 2 + dy, glyph);
                }
                break;
            case GEAR:
                glyph.setStrokeWidth(s * .073f);
                for (int i = 0; i < 8; i++) {
                    double center = i * Math.PI / 4;
                    for (int j = 0; j < 4; j++) {
                        double angle = center + (j == 0 ? -.22 : j == 1 ? -.14 : j == 2 ? .14 : .22);
                        float radius = s * (j == 0 || j == 3 ? .34f : .44f);
                        float px = x + s / 2 + (float) Math.cos(angle) * radius;
                        float py = y + s / 2 + (float) Math.sin(angle) * radius;
                        if (i == 0 && j == 0) path.moveTo(px, py);
                        else path.lineTo(px, py);
                    }
                }
                path.close();
                c.drawPath(path, glyph);
                c.drawCircle(x + s / 2, y + s / 2, s * .145f, glyph);
                break;
            case HELP:
                c.drawCircle(x + s / 2, y + s / 2, s * .41f, glyph);
                path.moveTo(x + s * .38f, y + s * .39f);
                path.cubicTo(x + s * .39f, y + s * .23f, x + s * .63f, y + s * .24f, x + s * .63f, y + s * .4f);
                path.cubicTo(x + s * .63f, y + s * .5f, x + s * .5f, y + s * .5f, x + s * .5f, y + s * .58f);
                c.drawPath(path, glyph);
                c.drawPoint(x + s / 2, y + s * .72f, glyph);
                break;
            case WIFI:
                for (int i = 0; i < 3; i++) {
                    float r = s * (.23f + i * .2f);
                    box.set(x + s / 2 - r, y + s * .83f - r, x + s / 2 + r, y + s * .83f + r);
                    c.drawArc(box, -132, 84, false, glyph);
                }
                solid();
                c.drawCircle(x + s / 2, y + s * .8f, s * .055f, glyph);
                break;
            case CHECK:
                line(x, y, s, .12f, .51f, .38f, .76f, .88f, .24f);
                c.drawPath(path, glyph);
                break;
            case UP: line(x, y, s, 0.22f, 0.66f, 0.5f, 0.36f, 0.78f, 0.66f); c.drawPath(path, glyph); break;
            case DOWN: line(x, y, s, 0.22f, 0.36f, 0.5f, 0.66f, 0.78f, 0.36f); c.drawPath(path, glyph); break;
            case LEFT: line(x, y, s, 0.64f, 0.22f, 0.34f, 0.5f, 0.64f, 0.78f); c.drawPath(path, glyph); break;
            case RIGHT: line(x, y, s, 0.36f, 0.22f, 0.66f, 0.5f, 0.36f, 0.78f); c.drawPath(path, glyph); break;
            case OK:
                text.setColor(glyph.getColor());
                text.setTextSize(s * 0.5f);
                c.drawText("OK", x + s / 2, y + s / 2 - (text.ascent() + text.descent()) / 2, text);
                break;
            case PLAY: solid(); triangle(x, y, s, 0.3f, 0.18f, 0.3f, 0.82f, 0.84f, 0.5f); c.drawPath(path, glyph); break;
            case PAUSE:
                solid();
                c.drawRect(x + s * 0.24f, y + s * 0.2f, x + s * 0.42f, y + s * 0.8f, glyph);
                c.drawRect(x + s * 0.58f, y + s * 0.2f, x + s * 0.76f, y + s * 0.8f, glyph);
                break;
            case PLAY_PAUSE:
                solid();
                triangle(x, y, s, 0.06f, 0.22f, 0.06f, 0.78f, 0.48f, 0.5f);
                c.drawPath(path, glyph);
                c.drawRect(x + s * 0.6f, y + s * 0.24f, x + s * 0.71f, y + s * 0.76f, glyph);
                c.drawRect(x + s * 0.82f, y + s * 0.24f, x + s * 0.93f, y + s * 0.76f, glyph);
                break;
            case REWIND:
                solid();
                triangle(x, y, s, 0.5f, 0.22f, 0.5f, 0.78f, 0.1f, 0.5f);
                triangle(x, y, s, 0.9f, 0.22f, 0.9f, 0.78f, 0.5f, 0.5f);
                c.drawPath(path, glyph);
                break;
            case FAST_FORWARD:
                solid();
                triangle(x, y, s, 0.1f, 0.22f, 0.1f, 0.78f, 0.5f, 0.5f);
                triangle(x, y, s, 0.5f, 0.22f, 0.5f, 0.78f, 0.9f, 0.5f);
                c.drawPath(path, glyph);
                break;
            case VOLUME_UP: case VOLUME_DOWN: case MUTE:
                Paint.Style keep = glyph.getStyle();
                solid();
                path.moveTo(x + s * 0.06f, y + s * 0.38f);
                path.lineTo(x + s * 0.24f, y + s * 0.38f);
                path.lineTo(x + s * 0.48f, y + s * 0.18f);
                path.lineTo(x + s * 0.48f, y + s * 0.82f);
                path.lineTo(x + s * 0.24f, y + s * 0.62f);
                path.lineTo(x + s * 0.06f, y + s * 0.62f);
                path.close();
                c.drawPath(path, glyph);
                glyph.setStyle(keep);
                float cx = x + s * 0.77f, cy = y + s * 0.5f, r = s * 0.15f;
                if (icon == Icon.MUTE) {
                    c.drawLine(cx - r, cy - r, cx + r, cy + r, glyph);
                    c.drawLine(cx - r, cy + r, cx + r, cy - r, glyph);
                } else {
                    c.drawLine(cx - r, cy, cx + r, cy, glyph);
                    if (icon == Icon.VOLUME_UP) c.drawLine(cx, cy - r, cx, cy + r, glyph);
                }
                break;
            case KEYBOARD:
                box.set(x + s * 0.04f, y + s * 0.22f, x + s * 0.96f, y + s * 0.78f);
                glyph.setStrokeWidth(Math.max(2f, s * 0.07f));
                c.drawRoundRect(box, s * 0.1f, s * 0.1f, glyph);
                for (int row = 0; row < 2; row++)
                    for (int col = 0; col < 5; col++)
                        c.drawPoint(x + s * (0.2f + col * 0.15f), y + s * (0.38f + row * 0.14f), glyph);
                c.drawLine(x + s * 0.3f, y + s * 0.66f, x + s * 0.7f, y + s * 0.66f, glyph);
                break;
            case SEARCH:
                c.drawCircle(x + s * 0.42f, y + s * 0.42f, s * 0.24f, glyph);
                c.drawLine(x + s * 0.6f, y + s * 0.6f, x + s * 0.86f, y + s * 0.86f, glyph);
                break;
            case CLOSE:
                line(x, y, s, 0.44f, 0.22f, 0.16f, 0.5f, 0.44f, 0.78f);
                path.moveTo(x + s * 0.18f, y + s * 0.5f);
                path.lineTo(x + s * 0.86f, y + s * 0.5f);
                c.drawPath(path, glyph);
                break;
            case ADD:
                c.drawLine(x + s * 0.5f, y + s * 0.16f, x + s * 0.5f, y + s * 0.84f, glyph);
                c.drawLine(x + s * 0.16f, y + s * 0.5f, x + s * 0.84f, y + s * 0.5f, glyph);
                break;
            case REMOTE:
                glyph.setStrokeWidth(Math.max(2f, s * 0.075f));
                box.set(x + s * 0.23f, y + s * 0.04f, x + s * 0.77f, y + s * 0.96f);
                c.drawRoundRect(box, s * 0.14f, s * 0.14f, glyph);
                c.drawCircle(x + s * 0.5f, y + s * 0.3f, s * 0.115f, glyph);
                c.drawPoint(x + s * 0.42f, y + s * 0.58f, glyph);
                c.drawPoint(x + s * 0.58f, y + s * 0.58f, glyph);
                c.drawPoint(x + s * 0.42f, y + s * 0.74f, glyph);
                c.drawPoint(x + s * 0.58f, y + s * 0.74f, glyph);
                break;
            case APPS:
                // Four rounded tiles, as an app launcher shows its apps.
                glyph.setStrokeWidth(Math.max(2f, s * 0.075f));
                float tile = s * 0.34f, gap = s * 0.14f, inset = (s - 2 * tile - gap) / 2f;
                for (int row = 0; row < 2; row++)
                    for (int col = 0; col < 2; col++) {
                        float left = x + inset + col * (tile + gap), top = y + inset + row * (tile + gap);
                        box.set(left, top, left + tile, top + tile);
                        c.drawRoundRect(box, s * 0.08f, s * 0.08f, glyph);
                    }
                break;
            case DOWNLOAD:
                line(x, y, s, .50f, .10f, .50f, .66f);
                line(x, y, s, .25f, .42f, .50f, .67f, .75f, .42f);
                line(x, y, s, .12f, .70f, .12f, .88f, .88f, .88f, .88f, .70f);
                c.drawPath(path, glyph);
                break;
            case BACKSPACE:
                line(x, y, s, 0.36f, 0.24f, 0.08f, 0.5f, 0.36f, 0.76f, 0.92f, 0.76f, 0.92f, 0.24f);
                path.close();
                c.drawPath(path, glyph);
                c.drawLine(x + s * 0.48f, y + s * 0.38f, x + s * 0.72f, y + s * 0.62f, glyph);
                c.drawLine(x + s * 0.48f, y + s * 0.62f, x + s * 0.72f, y + s * 0.38f, glyph);
                break;
            case ENTER:
                line(x, y, s, 0.84f, 0.2f, 0.84f, 0.62f, 0.18f, 0.62f);
                line(x, y, s, 0.36f, 0.44f, 0.16f, 0.62f, 0.36f, 0.8f);
                c.drawPath(path, glyph);
                break;
        }
    }

    private void solid() { glyph.setStyle(Paint.Style.FILL); }

    private void line(float x, float y, float s, float... points) {
        path.moveTo(x + s * points[0], y + s * points[1]);
        for (int i = 2; i + 1 < points.length; i += 2) path.lineTo(x + s * points[i], y + s * points[i + 1]);
    }

    private void triangle(float x, float y, float s, float x1, float y1, float x2, float y2, float x3, float y3) {
        path.moveTo(x + s * x1, y + s * y1);
        path.lineTo(x + s * x2, y + s * y2);
        path.lineTo(x + s * x3, y + s * y3);
        path.close();
    }
}
