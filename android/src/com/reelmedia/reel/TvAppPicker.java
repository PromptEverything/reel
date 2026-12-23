package com.reelmedia.reel;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import com.reelmedia.reel.remote.App;
import com.reelmedia.reel.remote.RemoteSession;
import com.reelmedia.reel.remote.Tv;
import static com.reelmedia.reel.ReelUi.*;

/** The remote's streaming apps. Build this only while the picker is on screen. */
final class TvAppPicker extends FrameLayout {
    private final RemoteSession session;
    private final Runnable close;
    private final ScrollView content;
    private final TextView where;
    private final LinearLayout grid;
    private final int tileWidth;
    private String identity;
    private Tv tv;
    private int columns;

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    TvAppPicker(Context context, RemoteSession session, Runnable close) {
        super(context);
        this.session = session;
        this.close = close;
        setBackgroundColor(0xd90b0e13);
        setOnClickListener(v -> close.run());
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        if (Build.VERSION.SDK_INT >= 28) setAccessibilityPaneTitle("Open an app");

        LinearLayout sheet = new LinearLayout(context) {
            @Override protected void onMeasure(int width, int height) {
                int available = Math.min(dp(440), MeasureSpec.getSize(width));
                super.onMeasure(MeasureSpec.makeMeasureSpec(available, MeasureSpec.EXACTLY), height);
            }
        };
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setBackground(panel(context, PANEL, EDGE, 22));
        sheet.setPadding(dp(16), dp(16), dp(16), dp(14));
        sheet.setClickable(true);
        LayoutParams at = new LayoutParams(-1, -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        at.setMargins(dp(10), dp(10), dp(10), dp(10));
        addView(sheet, at);

        // Keep Cancel within reach even when the grid scrolls at large type sizes.
        content = new ScrollView(context);
        sheet.addView(content, new LinearLayout.LayoutParams(-1, -2, 1));
        LinearLayout card = new LinearLayout(context);
        card.setOrientation(LinearLayout.VERTICAL);
        content.addView(card, new ScrollView.LayoutParams(-1, -2));
        TextView title = text(context, "Open an app", 21, WHITE);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setLetterSpacing(-.03f);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        card.addView(title);
        where = text(context, "", 14, MUTED);
        where.setPadding(0, dp(2), 0, dp(5));
        card.addView(where);

        // Keep type at the user's chosen size. Stack tiles when the longest name would break mid-word.
        TextView sample = text(context, "", 15, WHITE);
        sample.setTypeface(MEDIUM);
        float longest = 0;
        for (App app : App.values()) for (String word : app.label.split(" "))
            longest = Math.max(longest, sample.getPaint().measureText(word));
        tileWidth = dp(66) + (int) Math.ceil(longest);
        grid = new LinearLayout(context) {
            @Override protected void onMeasure(int width, int height) {
                int count = MeasureSpec.getSize(width) >= 2 * tileWidth + dp(10) ? 2 : 1;
                if (columns != count) {
                    columns = count;
                    fill();
                }
                super.onMeasure(width, height);
            }
        };
        grid.setOrientation(LinearLayout.VERTICAL);
        card.addView(grid, new LinearLayout.LayoutParams(-1, -2));

        TextView cancel = button(context, "Cancel", 15, GOLD, PANEL, EDGE);
        cancel.setContentDescription("Close the app list");
        cancel.setOnClickListener(v -> close.run());
        LinearLayout.LayoutParams bottom = new LinearLayout.LayoutParams(-1, -2);
        bottom.topMargin = dp(14);
        sheet.addView(cancel, bottom);
        sheet.setTranslationY(dp(32));
        sheet.animate().translationY(0).setDuration(160).setInterpolator(new android.view.animation.DecelerateInterpolator()).start();
        title.post(() -> {
            if (title.isShown()) title.performAccessibilityAction(AccessibilityNodeInfo.ACTION_ACCESSIBILITY_FOCUS, null);
        });
    }

    void showFor(Tv selected) {
        String key = selected == null ? "" : selected.id + "/" + selected.kind;
        String destination = selected == null ? "Choose a TV first. Use Find TVs or Add TV." : "On " + selected.name;
        if (!TextUtils.equals(where.getText(), destination)) where.setText(destination);
        if (TextUtils.equals(identity, key)) return;
        identity = key;
        tv = selected;
        content.scrollTo(0, 0);
        fill();
    }

    private void fill() {
        grid.removeAllViews();
        if (tv == null || columns == 0) return;
        LinearLayout row = null;
        for (App app : App.values()) {
            if (!app.offeredOn(tv)) continue;
            if (row == null || row.getChildCount() == columns) {
                row = new LinearLayout(getContext());
                LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-1, -2);
                at.topMargin = dp(10);
                grid.addView(row, at);
            }
            LinearLayout.LayoutParams tile = new LinearLayout.LayoutParams(0, -1, 1);
            if (row.getChildCount() > 0) tile.setMarginStart(dp(10));
            row.addView(appTile(app), tile);
        }
    }

    private View appTile(App app) {
        LinearLayout tile = new LinearLayout(getContext()) {
            @Override public CharSequence getAccessibilityClassName() { return android.widget.Button.class.getName(); }
        };
        tile.setGravity(Gravity.CENTER_VERTICAL);
        tile.setMinimumHeight(dp(60));
        tile.setPadding(dp(10), dp(10), dp(10), dp(10));
        tile.setBackground(buttonBackground(getContext(), 0xff1c232d, EDGE));
        tile.addView(new AppMark(getContext(), app), new LinearLayout.LayoutParams(dp(32), dp(32)));
        TextView name = text(getContext(), app.label, 15, WHITE);
        name.setTypeface(MEDIUM);
        name.setPaddingRelative(dp(10), 0, 0, 0);
        name.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        tile.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
        tile.setFocusable(true);
        tile.setContentDescription("Open " + app.label + " on the TV");
        tile.setOnClickListener(v -> {
            v.performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY);
            session.launch(app);
            close.run();
        });
        return tile;
    }

    // Local monograms and simple marks identify the TV's streaming apps.
    private static final class AppMark extends View {
        private final App app;
        private final android.graphics.Paint fill = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG),
                ink = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
        private final android.graphics.Path play = new android.graphics.Path();

        AppMark(Context context, App app) {
            super(context);
            this.app = app;
            ink.setTextAlign(android.graphics.Paint.Align.CENTER);
            ink.setFakeBoldText(true);
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        }

        @Override protected void onDraw(android.graphics.Canvas c) {
            float w = getWidth(), h = getHeight(), r = Math.min(w, h) / 2f, cx = w / 2f, cy = h / 2f;
            String letters;
            int paper, color = Color.WHITE;
            switch (app) {
                case REEL: paper = GOLD; color = BG; letters = null; break;
                case NETFLIX: paper = Color.rgb(229, 9, 20); letters = "N"; break;
                case YOUTUBE: paper = Color.rgb(255, 0, 51); letters = null; break;
                case DISNEY_PLUS: paper = 0xff147b9a; letters = "D+"; break;
                case PEACOCK: paper = Color.WHITE; color = Color.BLACK; letters = "P"; break;
                case PARAMOUNT_PLUS: paper = Color.rgb(0, 100, 255); letters = "P+"; break;
                case ROKU_CHANNEL: paper = Color.rgb(108, 28, 166); letters = "R"; break;
                default: paper = PANEL; letters = app.label.substring(0, 1);
            }
            fill.setColor(paper);
            c.drawCircle(cx, cy, r, fill);
            ink.setColor(color);
            if (letters == null) {
                // A play triangle, a little right of centre so it looks centred.
                play.reset();
                play.moveTo(cx - r * 0.3f, cy - r * 0.42f);
                play.lineTo(cx - r * 0.3f, cy + r * 0.42f);
                play.lineTo(cx + r * 0.48f, cy);
                play.close();
                c.drawPath(play, ink);
                return;
            }
            ink.setTextSize(r * (letters.length() == 1 ? 1.1f : 0.86f));
            c.drawText(letters, cx, cy - (ink.ascent() + ink.descent()) / 2f, ink);
        }
    }
}
