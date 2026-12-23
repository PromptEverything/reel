package com.reelmedia.reel;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;

/** Shared native controls. The APK builds without AndroidX or a generated R class. */
final class ReelUi {
    static final int BG = 0xff0b0e13, PANEL = 0xff131820, EDGE = 0xff303844,
            WHITE = 0xfff7f5ef, MUTED = 0xffa8b2c0, GOLD = 0xfff2c577, ERROR = 0xffffaaa0,
            FOCUS_ON_GOLD = 0xff835f1d;
    static final Typeface MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL);

    private ReelUi() {}

    private static int dp(Context context, int value) {
        return Math.round(value * context.getResources().getDisplayMetrics().density);
    }

    static TextView text(Context context, String value, int sp, int color) {
        TextView view = new TextView(context);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        view.setTextColor(color);
        return view;
    }

    static GradientDrawable panel(Context context, int fill, int edge, int radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setCornerRadius(dp(context, radius));
        shape.setColor(fill);
        if (edge != 0) shape.setStroke(dp(context, 1), edge);
        return shape;
    }

    private static StateListDrawable outlined(Context context, int fill, int edge, int radius) {
        GradientDrawable focused = panel(context, fill, 0, radius);
        focused.setStroke(dp(context, 2), fill == GOLD ? FOCUS_ON_GOLD : GOLD);
        StateListDrawable states = new StateListDrawable();
        states.addState(new int[] { android.R.attr.state_focused }, focused);
        states.addState(new int[0], panel(context, fill, edge, radius));
        return states;
    }

    static RippleDrawable buttonBackground(Context context, int fill, int edge) {
        return new RippleDrawable(ColorStateList.valueOf(fill == GOLD ? 0x30000000 : 0x30f2c577),
                outlined(context, fill, edge, 14), null);
    }

    static Button button(Context context, String label, int sp, int ink, int fill, int edge) {
        Button button = new Button(context);
        button.setText(label);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        button.setTextColor(ink);
        button.setTypeface(MEDIUM);
        button.setLetterSpacing(0);
        button.setAllCaps(false);
        button.setGravity(Gravity.CENTER);
        button.setStateListAnimator(null);
        button.setBackground(buttonBackground(context, fill, edge));
        button.setMinimumWidth(dp(context, 48));
        button.setMinWidth(dp(context, 48));
        button.setMinHeight(dp(context, 48));
        button.setPadding(dp(context, 14), dp(context, 8), dp(context, 14), dp(context, 8));
        return button;
    }

    static EditText field(Context context, String hint, int inputType) {
        EditText field = new EditText(context);
        field.setSingleLine(true);
        field.setInputType(inputType);
        field.setTextColor(WHITE);
        field.setHintTextColor(MUTED);
        field.setHint(hint);
        field.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        field.setBackground(outlined(context, 0xff11161e, 0xff606a79, 14));
        field.setMinHeight(dp(context, 54));
        field.setPadding(dp(context, 15), dp(context, 12), dp(context, 15), dp(context, 12));
        return field;
    }
}
