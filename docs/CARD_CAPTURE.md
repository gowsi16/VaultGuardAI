# OpenCV card candidate capture

In **Configuration > Model Configuration > Card Capture Settings**, choose **Contour candidates** to collect card-shaped crops without an ID card model. Set the minimum size, aspect tolerance, sharpness and stability duration for the camera resolution. Draw the **ID card presentation ROI** in Camera Configuration so processing stays near the person presenting a card.

Contour candidates are evidence for operator review. A phone, paper or another rectangle can have the same shape, so a contour does not verify that an ID card is genuine. Face crops are collected independently with the configured YuNet face detector.

To use a known card design, upload one or more reference images and choose **Reference matching**. The application copies them to private local storage, extracts ORB features and checks matches with RANSAC homography. An inconclusive match remains a candidate for review. Reference matching does not read text, recognize faces or establish employee identity. RFID is a separate reader event.

The detector searches each tracked person's upper body only while that person is in the presentation region. It retains up to three distinct stable samples per person and evidence type. Poor lighting, blur, glare, obstruction and small cards can prevent a usable capture. Physical vault crossings continue to be recorded when visual capture fails.
