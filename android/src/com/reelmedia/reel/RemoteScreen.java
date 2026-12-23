package com.reelmedia.reel;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.TextUtils;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import com.reelmedia.reel.remote.Key;
import com.reelmedia.reel.remote.RemoteSession;
import com.reelmedia.reel.remote.Tv;
import static com.reelmedia.reel.ReelUi.*;

/**
 * Phone remote for Roku and LG TVs. It talks to the TVs directly on the
 * home Wi-Fi (see com.reelmedia.reel.remote), so it works whether or not Reel itself is reachable.
 */
final class RemoteScreen extends FrameLayout implements RemoteSession.Listener {
    static final String SAVED_TVS = "tv_remote_tvs", SAVED_CHOICE = "tv_remote_selected";
    private static final int GREEN = 0xff8dd3a4;

    private final Activity activity;
    private final SharedPreferences preferences;
    private final Runnable onClose;
    private final RemoteSession session;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final java.util.Map<View, Integer> covered = new java.util.HashMap<View, Integer>();
    private final float density;
    private LinearLayout chips, keyboardPanel, rokuTransport, lgTransport, body;
    private FrameLayout tvPicker;
    private TextView tvMenu;
    private TextView status, find;
    private View dot;
    private RemoteButton menu, apps;
    private ScrollView scroll;
    private TvAppPicker appPicker;
    private EditText typed;
    private RemoteSession.Snapshot last;
    private boolean shown, destroyed;

    RemoteScreen(Activity activity, SharedPreferences preferences, Runnable onClose) {
        super(activity);
        this.activity = activity;
        this.preferences = preferences;
        this.onClose = onClose;
        density = getResources().getDisplayMetrics().density;
        session = new RemoteSession(new AndroidRemoteNet(activity), this, preferences.getString(SAVED_TVS, null),
                preferences.getString(SAVED_CHOICE, null));
        build();
    }

    private int dp(float value) { return (int) (value * density + 0.5f); }

    // ------------------------------------------------------------------ layout

    private void build() {
        setBackgroundColor(BG);
        setClickable(true);  // Nothing underneath (the media view) takes touches meant for the remote.
        setOnApplyWindowInsetsListener(new OnApplyWindowInsetsListener() {
            @Override public WindowInsets onApplyWindowInsets(View v, WindowInsets insets) {
                int left, top, right, bottom;
                if (Build.VERSION.SDK_INT >= 30) {
                    android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                    android.graphics.Insets ime = insets.getInsets(WindowInsets.Type.ime());
                    left = bars.left;
                    top = bars.top;
                    right = bars.right;
                    bottom = Math.max(bars.bottom, ime.bottom);
                } else {
                    left = insets.getSystemWindowInsetLeft();
                    top = insets.getSystemWindowInsetTop();
                    right = insets.getSystemWindowInsetRight();
                    bottom = insets.getSystemWindowInsetBottom();
                }
                v.setPadding(left, top, right, bottom);
                return insets;
            }
        });
        DisplayMetrics metrics = getResources().getDisplayMetrics();
        int widthDp = (int) (metrics.widthPixels / density), heightDp = (int) (metrics.heightPixels / density);
        int contentDp = Math.min(widthDp - 32, 420);
        int dpadDp = Math.max(190, Math.min(300, Math.min((int) (contentDp * 0.8f), heightDp - 592)));
        int roundDp = Math.max(52, Math.min(64, contentDp / 6));

        scroll = new ScrollView(activity);
        scroll.setFillViewport(true);
        scroll.setVerticalScrollBarEnabled(false);
        addView(scroll, new LayoutParams(-1, -1));
        LinearLayout column = new LinearLayout(activity);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setGravity(Gravity.CENTER_HORIZONTAL);
        column.setPadding(dp(12), dp(4), dp(12), dp(16));
        scroll.addView(column, new ScrollView.LayoutParams(-1, -2));

        // Header: close, title, find.
        LinearLayout header = row(Gravity.CENTER_VERTICAL);
        RemoteButton close = new RemoteButton(activity, RemoteButton.Icon.CLOSE, RemoteButton.Shape.FLAT, "Close the TV remote").onPress(onClose);
        header.addView(close, new LinearLayout.LayoutParams(dp(48), dp(48)));
        TextView title = text(activity, "TV remote", 21, WHITE);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setLetterSpacing(-.03f);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        title.setPadding(dp(4), 0, 0, 0);
        header.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        find = button(activity, "Find TVs", 14, GOLD, PANEL, EDGE);
        find.setCompoundDrawablesRelative(new ReelIcon(activity, RemoteButton.Icon.SEARCH, GOLD, 19), null, null, null);
        find.setCompoundDrawablePadding(dp(6));
        find.setContentDescription("Find TVs on this Wi-Fi");
        find.setOnClickListener(new OnClickListener() {
            @Override public void onClick(View v) { session.search(); }
        });
        header.addView(find);
        column.addView(header, new LinearLayout.LayoutParams(-1, -2));

        // Keep Add TV in reach even when saved TV names overflow.
        LinearLayout choices = row(Gravity.CENTER_VERTICAL);
        chips = row(Gravity.CENTER_VERTICAL);
        tvMenu = button(activity, "", 14, GOLD, 0xff30281e, 0xff9c7946);
        tvMenu.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        tvMenu.setSingleLine(true);
        tvMenu.setEllipsize(TextUtils.TruncateAt.END);
        tvMenu.setCompoundDrawablePadding(dp(6));
        tvMenu.setCompoundDrawablesRelative(null, null, new ReelIcon(activity, RemoteButton.Icon.DOWN, GOLD, 19), null);
        tvMenu.setOnClickListener(v -> chooseTv());
        tvMenu.setOnLongClickListener(v -> {
            if (last == null || last.selected == null) return false;
            confirmForget(last.selected);
            return true;
        });

        // Keep direct one-tap choices when they fit. Never leave half a label at a scrolling edge.
        tvPicker = new FrameLayout(activity) {
            @Override protected void onMeasure(int width, int height) {
                chips.measure(MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED), height);
                boolean overflow = chips.getChildCount() > 1 && chips.getMeasuredWidth() > MeasureSpec.getSize(width);
                chips.setVisibility(overflow ? GONE : VISIBLE);
                tvMenu.setVisibility(overflow ? VISIBLE : GONE);
                super.onMeasure(width, height);
            }
        };
        tvPicker.addView(chips, new LayoutParams(-2, -2));
        tvPicker.addView(tvMenu, new LayoutParams(-1, -2));
        LinearLayout.LayoutParams choiceArea = new LinearLayout.LayoutParams(0, -2, 1);
        choiceArea.setMarginEnd(dp(8));
        choices.addView(tvPicker, choiceArea);
        TextView add = button(activity, "Add TV", 14, WHITE, PANEL, EDGE);
        add.setCompoundDrawablesRelative(new ReelIcon(activity, RemoteButton.Icon.ADD, WHITE, 17), null, null, null);
        add.setCompoundDrawablePadding(dp(5));
        add.setContentDescription("Add a TV by its address");
        add.setOnClickListener(v -> askAddress());
        choices.addView(add);
        column.addView(choices, spaced(-1, 10));

        LinearLayout statusRow = row(Gravity.CENTER_VERTICAL);
        statusRow.setPadding(dp(8), dp(8), dp(8), dp(8));
        dot = new View(activity);
        LinearLayout.LayoutParams dotAt = new LinearLayout.LayoutParams(dp(8), dp(8));
        dotAt.rightMargin = dp(10);
        statusRow.addView(dot, dotAt);
        status = text(activity, "", 14, MUTED);
        status.setLineSpacing(0, 1.1f);
        status.setAccessibilityLiveRegion(ACCESSIBILITY_LIVE_REGION_POLITE);
        statusRow.addView(status, new LinearLayout.LayoutParams(0, -2, 1));
        column.addView(statusRow, spaced(-1, 4));

        buildKeyboard(column);

        // Multi-window resizing can change the available width without recreating the activity.
        body = new LinearLayout(activity) {
            @Override protected void onMeasure(int width, int height) {
                int available = Math.min(dp(428), MeasureSpec.getSize(width));
                super.onMeasure(MeasureSpec.makeMeasureSpec(available, MeasureSpec.EXACTLY), height);
            }
        };
        body.setOrientation(LinearLayout.VERTICAL);
        body.setGravity(Gravity.CENTER_HORIZONTAL);
        column.addView(body, new LinearLayout.LayoutParams(-1, -2));

        // Power, streaming apps and typing.
        LinearLayout top = row(Gravity.CENTER_VERTICAL);
        top.setPadding(dp(8), dp(12), dp(8), 0);
        top.addView(cell(press(new RemoteButton(activity, RemoteButton.Icon.POWER, RemoteButton.Shape.CIRCLE, "Power")
                .colors(RemoteButton.POWER_RED, PANEL), Key.POWER, 0), "Power", roundDp - 4));
        top.addView(new View(activity), new LinearLayout.LayoutParams(0, 1, 1));
        apps = new RemoteButton(activity, RemoteButton.Icon.APPS, RemoteButton.Shape.CIRCLE, "Open an app on the TV")
                .onPress(this::showApps);
        top.addView(cell(apps, "Apps", roundDp - 4));
        top.addView(new View(activity), new LinearLayout.LayoutParams(0, 1, 1));
        RemoteButton keyboard = new RemoteButton(activity, RemoteButton.Icon.KEYBOARD, RemoteButton.Shape.CIRCLE, "Type on the TV")
                .onPress(new Runnable() { @Override public void run() { toggleKeyboard(); } });
        top.addView(cell(keyboard, "Type", roundDp - 4));
        body.addView(top, new LinearLayout.LayoutParams(-1, -2));

        // Direction pad.
        int size = dp(dpadDp);
        LinearLayout.LayoutParams padAt = new LinearLayout.LayoutParams(size, size);
        padAt.topMargin = dp(6);
        body.addView(directionPad(size, scroll), padAt);

        // Back, home, options.
        LinearLayout nav = evenRow();
        nav.addView(cell(press(new RemoteButton(activity, RemoteButton.Icon.BACK, RemoteButton.Shape.CIRCLE, "Back"), Key.BACK, 0), "Back", roundDp), weight());
        nav.addView(cell(press(new RemoteButton(activity, RemoteButton.Icon.HOME, RemoteButton.Shape.CIRCLE, "Home"), Key.HOME, 0), "Home", roundDp), weight());
        menu = press(new RemoteButton(activity, RemoteButton.Icon.OPTIONS, RemoteButton.Shape.CIRCLE, "Options"), Key.MENU, 0);
        nav.addView(cell(menu, "Options", roundDp), weight());
        body.addView(nav, spaced(-1, 14));

        // Preserve the centers of the old round keys but let the entire key face accept a press.
        int height = Math.max(48, roundDp - 6);
        rokuTransport = evenRow();
        key(rokuTransport, RemoteButton.Icon.REWIND, "Rewind", Key.REWIND, 300, height);
        key(rokuTransport, RemoteButton.Icon.PLAY_PAUSE, "Play or pause", Key.PLAY_PAUSE, 0, height);
        key(rokuTransport, RemoteButton.Icon.FAST_FORWARD, "Fast forward", Key.FAST_FORWARD, 300, height);
        body.addView(rokuTransport, spaced(-1, 10));

        lgTransport = evenRow();
        key(lgTransport, RemoteButton.Icon.REWIND, "Rewind", Key.REWIND, 300, height);
        key(lgTransport, RemoteButton.Icon.PLAY, "Play", Key.PLAY, 0, height);
        key(lgTransport, RemoteButton.Icon.PAUSE, "Pause", Key.PAUSE, 0, height);
        key(lgTransport, RemoteButton.Icon.FAST_FORWARD, "Fast forward", Key.FAST_FORWARD, 300, height);
        lgTransport.setVisibility(GONE);
        body.addView(lgTransport, spaced(-1, 10));

        LinearLayout volume = evenRow();
        key(volume, RemoteButton.Icon.VOLUME_DOWN, "Volume down", Key.VOLUME_DOWN, 160, height);
        key(volume, RemoteButton.Icon.MUTE, "Mute", Key.MUTE, 0, height);
        key(volume, RemoteButton.Icon.VOLUME_UP, "Volume up", Key.VOLUME_UP, 160, height);
        body.addView(volume, spaced(-1, 10));

        TextView hint = text(activity, "Your phone’s volume keys also control the TV.", 12, MUTED);
        hint.setGravity(Gravity.CENTER);
        body.addView(hint, spaced(-1, 12));
    }

    private FrameLayout directionPad(int size, ScrollView scroll) {
        RemoteButton up = press(new RemoteButton(activity, RemoteButton.Icon.UP, RemoteButton.Shape.FLAT, "Up"), Key.UP, 110);
        RemoteButton down = press(new RemoteButton(activity, RemoteButton.Icon.DOWN, RemoteButton.Shape.FLAT, "Down"), Key.DOWN, 110);
        RemoteButton left = press(new RemoteButton(activity, RemoteButton.Icon.LEFT, RemoteButton.Shape.FLAT, "Left"), Key.LEFT, 110);
        RemoteButton right = press(new RemoteButton(activity, RemoteButton.Icon.RIGHT, RemoteButton.Shape.FLAT, "Right"), Key.RIGHT, 110);
        RemoteButton ok = press(new RemoteButton(activity, RemoteButton.Icon.OK, RemoteButton.Shape.CIRCLE, "OK"), Key.OK, 0)
                .colors(BG, GOLD);
        FrameLayout pad = new FrameLayout(activity) {
            private static final float HUB = .44f;
            private final Paint seam = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final int slop = ViewConfiguration.get(activity).getScaledTouchSlop();
            private RemoteButton active;
            private float startX, startY;

            // Keep the five buttons for drawing, keyboard focus and TalkBack. Touch follows the
            // circular face and its diagonal seams, including where a wedge overlaps OK's corners.
            private RemoteButton target(float x, float y) {
                float r = getWidth() / 2f;
                float dx = x - r, dy = y - r, distance2 = dx * dx + dy * dy;
                if (distance2 > r * r) return null;
                if (distance2 <= HUB * HUB * r * r) return ok;
                if (Math.abs(dx) > Math.abs(dy)) return dx < 0 ? left : right;
                return dy < 0 ? up : down;
            }

            @Override public boolean onInterceptTouchEvent(MotionEvent event) { return true; }

            @Override public boolean onTouchEvent(MotionEvent event) {
                int action = event.getActionMasked();
                if (action == MotionEvent.ACTION_DOWN) {
                    startX = event.getX();
                    startY = event.getY();
                    active = target(startX, startY);
                    if (active == null || !active.isEnabled()) return false;
                    active.beginTouch(scroll.canScrollVertically(-1) || scroll.canScrollVertically(1));
                } else if (active != null) {
                    float dx = event.getX() - startX, dy = event.getY() - startY;
                    boolean cancel = action == MotionEvent.ACTION_CANCEL || action == MotionEvent.ACTION_POINTER_DOWN
                            || dx * dx + dy * dy > slop * slop;
                    if (cancel || action == MotionEvent.ACTION_UP) {
                        active.endTouch(!cancel);
                        active = null;
                    }
                }
                return true;
            }

            @Override protected void onDraw(Canvas canvas) {
                super.onDraw(canvas);
                float radius = getWidth() / 2f;
                canvas.save();
                canvas.translate(radius, radius);
                canvas.rotate(45);
                seam.setColor(BG);
                seam.setStyle(Paint.Style.FILL);
                canvas.drawCircle(0, 0, HUB * radius, seam);
                seam.setStrokeWidth(dp(1));
                for (int i = 0; i < 4; i++) {
                    canvas.drawLine(radius * HUB, 0, radius * .98f, 0, seam);
                    canvas.rotate(90);
                }
                seam.setStyle(Paint.Style.STROKE);
                seam.setColor(EDGE);
                canvas.drawCircle(0, 0, HUB * radius, seam);
                canvas.restore();
            }
        };
        GradientDrawable ring = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[] { 0xff272f3a, 0xff1e252f, 0xff151b23 });
        ring.setShape(GradientDrawable.OVAL);
        ring.setStroke(dp(1), 0xff39424d);
        pad.setBackground(ring);
        pad.setWillNotDraw(false);
        int arm = (int) (size * 0.3f), wide = (int) (size * 0.36f), okSize = (int) (size * 0.38f);
        pad.addView(up, new LayoutParams(wide, arm, Gravity.TOP | Gravity.CENTER_HORIZONTAL));
        pad.addView(down, new LayoutParams(wide, arm, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL));
        pad.addView(left, new LayoutParams(arm, wide, Gravity.LEFT | Gravity.CENTER_VERTICAL));
        pad.addView(right, new LayoutParams(arm, wide, Gravity.RIGHT | Gravity.CENTER_VERTICAL));
        pad.addView(ok, new LayoutParams(okSize, okSize, Gravity.CENTER));
        return pad;
    }

    private void key(LinearLayout row, RemoteButton.Icon icon, String label, Key key, int repeat, int height) {
        RemoteButton control = press(new RemoteButton(activity, icon, RemoteButton.Shape.PILL, label), key, repeat);
        if (key == Key.PLAY || key == Key.PLAY_PAUSE || key == Key.PAUSE) control.colors(GOLD, PANEL);
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(0, dp(height), 1);
        at.leftMargin = at.rightMargin = dp(4);
        row.addView(control, at);
    }

    private void buildKeyboard(LinearLayout column) {
        keyboardPanel = new LinearLayout(activity);
        keyboardPanel.setOrientation(LinearLayout.VERTICAL);
        keyboardPanel.setBackground(panel(activity, PANEL, EDGE, 18));
        keyboardPanel.setPadding(dp(12), dp(10), dp(12), dp(10));
        typed = field(activity, "Text to type on the TV", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        typed.setImeOptions(EditorInfo.IME_ACTION_SEND | EditorInfo.IME_FLAG_NO_EXTRACT_UI);
        typed.setContentDescription("Text to type on the TV");
        typed.setOnEditorActionListener(new TextView.OnEditorActionListener() {
            @Override public boolean onEditorAction(TextView v, int action, KeyEvent event) {
                if (action == EditorInfo.IME_ACTION_SEND || (event != null && event.getKeyCode() == KeyEvent.KEYCODE_ENTER
                        && event.getAction() == KeyEvent.ACTION_DOWN)) { sendTyped(); return true; }
                return false;
            }
        });
        keyboardPanel.addView(typed, new LinearLayout.LayoutParams(-1, -2));
        LinearLayout actions = row(Gravity.CENTER_VERTICAL);
        RemoteButton delete = new RemoteButton(activity, RemoteButton.Icon.BACKSPACE, RemoteButton.Shape.CIRCLE, "Delete a letter on the TV")
                .onPress(new Runnable() { @Override public void run() { session.backspace(); } }).repeating(160);
        actions.addView(delete, new LinearLayout.LayoutParams(dp(48), dp(48)));
        RemoteButton enter = new RemoteButton(activity, RemoteButton.Icon.ENTER, RemoteButton.Shape.CIRCLE, "Enter on the TV")
                .onPress(new Runnable() { @Override public void run() { session.enter(); } });
        LinearLayout.LayoutParams enterAt = new LinearLayout.LayoutParams(dp(48), dp(48));
        enterAt.leftMargin = dp(10);
        actions.addView(enter, enterAt);
        // The hint needs room to wrap at larger text sizes without crowding Send.
        TextView note = text(activity, "Select a text box on the TV first.", 12, MUTED);
        boolean narrow = getResources().getConfiguration().screenWidthDp < 360 || getResources().getConfiguration().fontScale > 1.2f;
        if (narrow) {
            keyboardPanel.addView(note, spaced(-1, 6));
            actions.addView(new View(activity), new LinearLayout.LayoutParams(0, 1, 1));
        } else {
            note.setPadding(dp(10), 0, dp(6), 0);
            actions.addView(note, new LinearLayout.LayoutParams(0, -2, 1));
        }
        TextView send = button(activity, "Send", 14, BG, GOLD, 0);
        send.setContentDescription("Send the text to the TV");
        send.setOnClickListener(new OnClickListener() {
            @Override public void onClick(View v) { sendTyped(); }
        });
        actions.addView(send);
        LinearLayout.LayoutParams actionsAt = new LinearLayout.LayoutParams(-1, -2);
        actionsAt.topMargin = dp(6);
        keyboardPanel.addView(actions, actionsAt);
        keyboardPanel.setVisibility(GONE);
        LinearLayout.LayoutParams panelAt = new LinearLayout.LayoutParams(-1, -2);
        panelAt.topMargin = dp(10);
        column.addView(keyboardPanel, panelAt);
    }

    private RemoteButton press(RemoteButton button, final Key key, int repeat) {
        return button.onPress(new Runnable() { @Override public void run() { session.press(key); } }).repeating(repeat);
    }

    private LinearLayout row(int gravity) {
        LinearLayout row = new LinearLayout(activity);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(gravity);
        return row;
    }

    private LinearLayout evenRow() { return row(Gravity.CENTER); }

    private LinearLayout.LayoutParams weight() { return new LinearLayout.LayoutParams(0, -2, 1); }

    private LinearLayout.LayoutParams spaced(int width, int topDp) {
        LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(width, -2);
        at.topMargin = dp(topDp);
        return at;
    }

    /** A round button with an optional caption beneath it. */
    private View cell(RemoteButton button, String caption, int sizeDp) {
        LinearLayout cell = new LinearLayout(activity);
        cell.setOrientation(LinearLayout.VERTICAL);
        cell.setGravity(Gravity.CENTER_HORIZONTAL);
        cell.addView(button, new LinearLayout.LayoutParams(dp(sizeDp), dp(sizeDp)));
        if (caption != null) {
            TextView label = text(activity, caption, 12, MUTED);
            label.setPadding(0, dp(2), 0, 0);
            label.setGravity(Gravity.CENTER);
            label.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            label.setTag("caption");
            cell.addView(label, new LinearLayout.LayoutParams(-2, -2));
        }
        return cell;
    }

    // ------------------------------------------------------------------ state

    @Override public void changed(final RemoteSession.Snapshot snapshot) {
        ui.post(new Runnable() {
            @Override public void run() { if (!destroyed) render(snapshot); }
        });
    }

    @Override public void save(String tvs, String selected) {
        SharedPreferences.Editor edit = preferences.edit().putString(SAVED_TVS, tvs);
        if (selected == null) edit.remove(SAVED_CHOICE);
        else edit.putString(SAVED_CHOICE, selected);
        edit.apply();
    }

    private static String tvLabel(Tv tv) {
        return tv.name.equals(Tv.defaultName(tv.kind)) ? tv.name : tv.kindLabel() + " · " + tv.name;
    }

    private void chooseTv() {
        RemoteSession.Snapshot snapshot = last;
        if (snapshot == null || snapshot.tvs.isEmpty()) return;
        String[] titles = new String[snapshot.tvs.size()];
        int selected = -1;
        for (int i = 0; i < titles.length; i++) {
            Tv tv = snapshot.tvs.get(i);
            titles[i] = tvLabel(tv);
            if (snapshot.selected != null && snapshot.selected.id.equals(tv.id)) selected = i;
        }
        AlertDialog menu = new AlertDialog.Builder(activity).setTitle("Choose a TV")
                .setSingleChoiceItems(titles, selected, (dialog, index) -> {
                    dialog.dismiss();
                    session.select(snapshot.tvs.get(index).id);
                }).setNegativeButton("Cancel", null).show();
        menu.getListView().setOnItemLongClickListener((parent, view, index, id) -> {
            menu.dismiss();
            confirmForget(snapshot.tvs.get(index));
            return true;
        });
    }

    private TextView tvChoice(Tv tv) {
        TextView chip = button(activity, "", 14, WHITE, PANEL, EDGE);
        chip.setTag(tv);
        chip.setSingleLine(true);
        chip.setEllipsize(TextUtils.TruncateAt.END);
        chip.setPadding(dp(10), dp(8), dp(10), dp(8));
        chip.setCompoundDrawablePadding(dp(5));
        chip.setOnClickListener(v -> session.select(tv.id));
        chip.setOnLongClickListener(v -> { confirmForget(tv); return true; });
        return chip;
    }

    /** Status updates must not replace the chip under a finger or keyboard focus. */
    private void updateChoices(RemoteSession.Snapshot s) {
        tvPicker.setVisibility(s.tvs.isEmpty() ? GONE : VISIBLE);
        String selection = s.selected == null ? "Choose a TV" : s.selected.name;
        if (!TextUtils.equals(selection, tvMenu.getText())) tvMenu.setText(selection);
        tvMenu.setContentDescription(s.selected == null ? selection : "Choose a TV. Controlling " + tvLabel(s.selected));
        while (chips.getChildCount() > s.tvs.size()) chips.removeViewAt(chips.getChildCount() - 1);
        for (int i = 0; i < s.tvs.size(); i++) {
            Tv tv = s.tvs.get(i);
            TextView chip = (TextView) chips.getChildAt(i);
            if (chip == null || chip.getTag() != tv) {
                if (chip != null) chips.removeViewAt(i);
                chip = tvChoice(tv);
                LinearLayout.LayoutParams at = new LinearLayout.LayoutParams(-2, -2);
                if (i > 0) at.setMarginStart(dp(8));
                chips.addView(chip, i, at);
            }
            boolean chosen = s.selected != null && s.selected.id.equals(tv.id);
            String title = tvLabel(tv);
            if (chosen == chip.isSelected() && TextUtils.equals(title, chip.getText())) continue;
            chip.setText(title);
            chip.setContentDescription((chosen ? "Controlling " : "Control ") + tv.kindLabel() + " TV " + tv.name);
            chip.setSelected(chosen);
            chip.setTextColor(chosen ? GOLD : WHITE);
            chip.setBackground(buttonBackground(activity, chosen ? 0xff30281e : PANEL, chosen ? 0xff9c7946 : EDGE));
            chip.setCompoundDrawablesRelative(chosen ? new ReelIcon(activity, RemoteButton.Icon.CHECK, GOLD, 16) : null, null, null, null);
        }
    }

    private void render(RemoteSession.Snapshot s) {
        last = s;
        updateChoices(s);
        if (!TextUtils.equals(status.getText(), s.message)) {
            status.setContentDescription("TV remote status. " + s.message);
            status.setText(s.message);
        }
        int color;
        switch (s.state) {
            case READY: color = GREEN; break;
            case WAITING_FOR_ALLOW: case NEEDS_SETTING: color = GOLD; break;
            case UNREACHABLE: case FAILED: color = ERROR; break;
            default: color = MUTED;
        }
        dot.setBackground(panel(activity, color, 0, 4));
        status.setTextColor(color == ERROR || color == GOLD ? color : MUTED);
        find.setText(s.searching ? "Searching…" : "Find TVs");
        find.setEnabled(!s.searching);
        find.setAlpha(s.searching ? 0.6f : 1f);

        boolean lg = s.selected != null && !s.selected.isRoku();
        menu.setIcon(lg ? RemoteButton.Icon.GEAR : RemoteButton.Icon.OPTIONS, lg ? "Settings" : "Options");
        View captionHolder = (View) menu.getParent();
        if (captionHolder instanceof ViewGroup) {
            View caption = ((ViewGroup) captionHolder).findViewWithTag("caption");
            if (caption instanceof TextView) ((TextView) caption).setText(lg ? "Settings" : "Options");
        }
        lgTransport.setVisibility(lg ? VISIBLE : GONE);
        rokuTransport.setVisibility(lg ? GONE : VISIBLE);
        body.setAlpha(s.selected == null ? 0.45f : 1f);
        if (appPicker != null) appPicker.showFor(s.selected);
    }

    private void showApps() {
        if (appPicker != null) return;
        InputMethodManager ime = (InputMethodManager) activity.getSystemService(Context.INPUT_METHOD_SERVICE);
        if (ime != null) ime.hideSoftInputFromWindow(getWindowToken(), 0);
        scroll.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        scroll.setDescendantFocusability(FOCUS_BLOCK_DESCENDANTS);
        appPicker = new TvAppPicker(activity, session, this::hideApps);
        addView(appPicker, new LayoutParams(-1, -1));
        appPicker.showFor(last == null ? null : last.selected);
    }

    private void hideApps() {
        if (appPicker == null) return;
        removeView(appPicker);
        appPicker = null;
        scroll.setDescendantFocusability(FOCUS_AFTER_DESCENDANTS);
        scroll.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_AUTO);
        if (!isInTouchMode()) apps.requestFocus();
    }

    private void confirmForget(final Tv tv) {
        new AlertDialog.Builder(activity).setTitle("Forget " + tv.name + "?")
                .setMessage("The remote stops showing this TV until Find TVs finds it again." + (tv.isRoku() ? ""
                        : " The LG TV will then ask once more whether to allow this phone."))
                .setPositiveButton("Forget", new android.content.DialogInterface.OnClickListener() {
                    @Override public void onClick(android.content.DialogInterface d, int w) { session.forget(tv.id); }
                }).setNegativeButton("Keep", null).show();
    }

    private void askAddress() {
        final EditText input = field(activity, "Private IPv4 address", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setContentDescription("TV address");
        FrameLayout box = new FrameLayout(activity);
        box.setPadding(dp(22), dp(4), dp(22), 0);
        box.addView(input);
        new AlertDialog.Builder(activity).setTitle("Add a TV by its address")
                .setMessage("Use this if Find TVs does not see a TV. The TV's network settings show its IP address.")
                .setView(box)
                .setPositiveButton("Add", new android.content.DialogInterface.OnClickListener() {
                    @Override public void onClick(android.content.DialogInterface d, int w) { session.add(input.getText().toString()); }
                }).setNegativeButton("Cancel", null).show();
    }

    private void toggleKeyboard() {
        InputMethodManager keyboard = (InputMethodManager) activity.getSystemService(Context.INPUT_METHOD_SERVICE);
        if (keyboardPanel.getVisibility() == VISIBLE) {
            keyboardPanel.setVisibility(GONE);
            if (keyboard != null) keyboard.hideSoftInputFromWindow(typed.getWindowToken(), 0);
            return;
        }
        keyboardPanel.setVisibility(VISIBLE);
        typed.requestFocus();
        if (keyboard != null) keyboard.showSoftInput(typed, InputMethodManager.SHOW_IMPLICIT);
    }

    private void sendTyped() {
        String value = typed.getText().toString();
        if (value.isEmpty()) return;
        session.text(value);
        typed.setText("");
    }

    // ------------------------------------------------------------------ lifecycle, from MainActivity

    boolean open() { return shown; }

    void show() {
        if (shown) return;
        shown = true;
        setVisibility(VISIBLE);
        coverBehind(true);
        requestApplyInsets();
        session.open();
    }

    void hide() {
        if (!shown) return;
        shown = false;
        InputMethodManager keyboard = (InputMethodManager) activity.getSystemService(Context.INPUT_METHOD_SERVICE);
        if (keyboard != null) keyboard.hideSoftInputFromWindow(getWindowToken(), 0);
        keyboardPanel.setVisibility(GONE);
        hideApps();
        setVisibility(GONE);
        coverBehind(false);
        session.close();
    }

    /** While the remote is open, screen readers see only the remote, not the Reel page under it. */
    private void coverBehind(boolean cover) {
        if (!(getParent() instanceof ViewGroup)) return;
        ViewGroup parent = (ViewGroup) getParent();
        if (cover) {
            for (int i = 0; i < parent.getChildCount(); i++) {
                View view = parent.getChildAt(i);
                if (view == this || covered.containsKey(view)) continue;
                covered.put(view, view.getImportantForAccessibility());
                view.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
            }
        } else {
            for (java.util.Map.Entry<View, Integer> entry : covered.entrySet()) entry.getKey().setImportantForAccessibility(entry.getValue());
            covered.clear();
        }
    }

    /** Close the topmost panel before leaving the remote. */
    void back() {
        if (appPicker != null) hideApps();
        else if (keyboardPanel.getVisibility() == VISIBLE) toggleKeyboard();
        else onClose.run();
    }

    void pause() { if (shown) session.close(); }

    void resume() { if (shown) session.open(); }

    void destroy() {
        destroyed = true;
        session.shutdown();
    }

    /** The phone's volume buttons control the TV while the remote is open. */
    boolean volumeKey(KeyEvent event) {
        Key key;
        switch (event.getKeyCode()) {
            case KeyEvent.KEYCODE_VOLUME_UP: key = Key.VOLUME_UP; break;
            case KeyEvent.KEYCODE_VOLUME_DOWN: key = Key.VOLUME_DOWN; break;
            case KeyEvent.KEYCODE_VOLUME_MUTE: key = Key.MUTE; break;
            default: return false;
        }
        if (last == null || last.selected == null) return false;  // No TV: leave the phone's own volume alone.
        if (event.getAction() == KeyEvent.ACTION_DOWN) session.press(key);
        return true;
    }
}
