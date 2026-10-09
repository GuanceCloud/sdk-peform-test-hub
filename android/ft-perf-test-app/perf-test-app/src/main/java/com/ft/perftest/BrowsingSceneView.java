package com.ft.perftest;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Real synthetic UI content, including decoded network images, for Replay. */
final class BrowsingSceneView extends LinearLayout {
    private final TextView title;
    private final ImageView image;
    private final TextView imagePlaceholder;
    private final ScrollView scroll;
    private final LinearLayout content;
    private String page = "list";
    private Bitmap listImage, detailImage;

    BrowsingSceneView(Context context) {
        super(context);
        setOrientation(VERTICAL);
        setBackgroundColor(0xfff4f6fb);
        setPadding(dp(20), dp(10), dp(20), dp(10));
        TextView caption = new TextView(context);
        caption.setText("WORKLOAD PREVIEW"); caption.setTextSize(10); caption.setTextColor(0xff62718a);
        caption.setLetterSpacing(.08f); addView(caption);
        title = new TextView(context); title.setTextSize(16); title.setTextColor(0xff17243d);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD); title.setPadding(0, dp(3), 0, dp(6)); addView(title);
        FrameLayout imageFrame = new FrameLayout(context);
        GradientDrawable imageBackground = new GradientDrawable(); imageBackground.setColor(0xffe8edf6);
        imageBackground.setCornerRadius(dp(12)); imageFrame.setBackground(imageBackground);
        imageFrame.setClipToOutline(true);
        image = new ImageView(context);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        image.setContentDescription("Synthetic network image");
        imageFrame.addView(image, new FrameLayout.LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));
        imagePlaceholder = new TextView(context);
        imagePlaceholder.setText("Network images appear during the run"); imagePlaceholder.setTextSize(12);
        imagePlaceholder.setTextColor(0xff62718a); imagePlaceholder.setGravity(Gravity.CENTER);
        imageFrame.addView(imagePlaceholder, new FrameLayout.LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));
        addView(imageFrame, new LayoutParams(LayoutParams.MATCH_PARENT, dp(96)));
        scroll = new ScrollView(context);
        content = new LinearLayout(context); content.setOrientation(VERTICAL);
        scroll.addView(content);
        addView(scroll, new LayoutParams(LayoutParams.MATCH_PARENT, dp(120)));
        renderPage("list");
    }

    boolean apply(BrowsingWorkload.Step step, Bitmap bitmap) {
        if (step.has(BrowsingWorkload.VIEW)) {
            if (step.cycle == 0 && step.second == 0) { listImage = null; detailImage = null; }
            renderPage(step.page);
        }
        if (step.has(BrowsingWorkload.SCROLL)) scroll.scrollTo(0, dp(step.second * 8));
        if (step.businessAction) title.setText(("detail".equals(page) ? "Item details" : "Browse items") + " · selection " + step.second);
        if (bitmap != null) {
            if ("detail".equals(step.page)) detailImage = bitmap; else listImage = bitmap;
            if (!page.equals(step.page)) return false;
            image.setImageBitmap(bitmap);
            imagePlaceholder.setVisibility(View.GONE);
        }
        return true;
    }

    private void renderPage(String selected) {
        page = selected;
        title.setText("detail".equals(page) ? "Item details" : "Browse items");
        image.setImageBitmap("detail".equals(page) ? detailImage : listImage);
        imagePlaceholder.setVisibility(("detail".equals(page) ? detailImage : listImage) == null ? View.VISIBLE : View.GONE);
        content.removeAllViews();
        for (int i = 0; i < 24; i++) {
            TextView row = new TextView(getContext());
            row.setText(("detail".equals(page) ? "Detail paragraph " : "List item ") + (i + 1));
            row.setTextSize(14); row.setTextColor(0xff17243d); row.setPadding(dp(12), dp(8), dp(12), dp(8));
            content.addView(row);
        }
        scroll.scrollTo(0, 0);
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
}
