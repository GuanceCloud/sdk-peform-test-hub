package com.ft.perftest;

import android.content.Context;
import android.graphics.Bitmap;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Real synthetic UI content, including decoded network images, for Replay. */
final class BrowsingSceneView extends LinearLayout {
    private final TextView title;
    private final ImageView image;
    private final ScrollView scroll;
    private final LinearLayout content;
    private String page = "list";
    private Bitmap listImage, detailImage;

    BrowsingSceneView(Context context) {
        super(context);
        setOrientation(VERTICAL);
        setBackgroundColor(0xfff3f4f6);
        title = new TextView(context); title.setTextSize(18); addView(title);
        image = new ImageView(context);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        image.setContentDescription("Synthetic network image");
        addView(image, new LayoutParams(LayoutParams.MATCH_PARENT, dp(96)));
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
        }
        return true;
    }

    private void renderPage(String selected) {
        page = selected;
        title.setText("detail".equals(page) ? "Item details" : "Browse items");
        image.setImageBitmap("detail".equals(page) ? detailImage : listImage);
        content.removeAllViews();
        for (int i = 0; i < 24; i++) {
            TextView row = new TextView(getContext());
            row.setText(("detail".equals(page) ? "Detail paragraph " : "List item ") + (i + 1));
            row.setTextSize(16); row.setPadding(dp(12), dp(8), dp(12), dp(8));
            content.addView(row);
        }
        scroll.scrollTo(0, 0);
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
}
