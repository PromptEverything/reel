package com.reelmedia.reel;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.*;
import android.provider.Settings;
import android.view.View;
import android.view.animation.DecelerateInterpolator;

/** A single, resolution-independent wordmark for launch, connection and the toolbar. */
public final class LaunchView extends View {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path play = new Path();
    private final float width;
    private final ValueAnimator animator;
    private float progress = 0;
    public LaunchView(Context context) {
        this(context, true);
    }

    static View wordmark(Context context) { return new LaunchView(context, false); }

    private LaunchView(Context context, boolean launch) {
        super(context);
        play.moveTo(-6,-12);
        play.lineTo(13,0);
        play.lineTo(-6,12);
        play.close();
        paint.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        paint.setTextSize(64);
        paint.setLetterSpacing(-.06f);
        width = 52 + 13 + paint.measureText("reel") + 14;
        setContentDescription(launch ? "Opening Reel" : "Reel");
        setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_YES);
        if (!launch) {
            progress = 1f;
            animator = null;
            return;
        }
        setBackgroundColor(ReelUi.BG);
        setClickable(true);
        boolean reducedMotion = Settings.Global.getFloat(context.getContentResolver(), Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f;
        animator = ValueAnimator.ofFloat(0f,1f);
        animator.setDuration(1000);
        animator.setInterpolator(new DecelerateInterpolator());
        animator.addUpdateListener(a -> {progress = (float)a.getAnimatedValue(); invalidate();});
        if(reducedMotion)progress=1f; else animator.start();
    }
    private float clamp(float value){return Math.max(0f,Math.min(1f,value));}
    @Override protected void onDraw(Canvas canvas){
        super.onDraw(canvas);
        boolean launch = animator != null;
        float scale = launch ? getResources().getDisplayMetrics().density : getHeight() / 64f;
        scale = Math.min(scale, getWidth() / width);
        canvas.save();
        canvas.translate(launch ? (getWidth() - width * scale) / 2 : 0, getHeight() / 2f);
        canvas.scale(scale,scale);
        float reveal=clamp((progress-.16f)/.72f), appear=clamp(progress/.4f);
        canvas.save();
        float center = 26 + (width / 2 - 26) * (1 - reveal);
        canvas.translate(center, 0);
        float pop=.72f+.28f*appear;
        canvas.scale(pop,pop);
        paint.setColor(ReelUi.GOLD);paint.setAlpha((int)(255*appear));
        canvas.drawRoundRect(-26,-26,26,26,14,14,paint);
        paint.setColor(ReelUi.BG);paint.setAlpha((int)(255*appear));canvas.drawPath(play,paint);
        canvas.restore();
        canvas.clipRect(center + 30, -32, width, 32);
        canvas.translate(14 * (1 - reveal), 0);
        paint.setColor(ReelUi.WHITE);paint.setAlpha((int)(255*reveal));
        canvas.drawText("reel",65,21,paint);
        paint.setColor(ReelUi.GOLD);paint.setAlpha((int)(255*reveal));
        canvas.drawCircle(width-5,16,5,paint);
        paint.setAlpha(255);
        canvas.restore();
    }
    @Override protected void onDetachedFromWindow(){if(animator!=null)animator.cancel();super.onDetachedFromWindow();}
}
