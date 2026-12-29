"""Conservative OpenCV card candidates; geometry alone never verifies an ID card."""
from pathlib import Path

import cv2
import numpy as np


def _ordered(points):
    points = np.asarray(points, np.float32).reshape(4, 2)
    total = points.sum(axis=1)
    diff = np.diff(points, axis=1).ravel()
    return np.array([points[np.argmin(total)], points[np.argmin(diff)],
                     points[np.argmax(total)], points[np.argmax(diff)]], np.float32)


def _warp(image, corners):
    corners = _ordered(corners)
    width = int(max(np.linalg.norm(corners[1] - corners[0]), np.linalg.norm(corners[2] - corners[3])))
    height = int(max(np.linalg.norm(corners[3] - corners[0]), np.linalg.norm(corners[2] - corners[1])))
    if min(width, height) < 2:
        return None
    target = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], np.float32)
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(corners, target), (width, height))


class CardCandidateDetector:
    """Detect card-shaped quadrilaterals within one person's upper body."""

    def __init__(self, settings=None, references=()):
        self.settings = settings or {}
        self.orb = cv2.ORB_create(nfeatures=700)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.references = []
        for path in references:
            if not Path(path).is_file():
                continue
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if image is None or min(image.shape[:2]) < 32:
                continue
            keypoints, descriptors = self.orb.detectAndCompute(image, None)
            if descriptors is not None and len(keypoints) >= 12:
                self.references.append((Path(path).name, image.shape, keypoints, descriptors))

    def _match(self, image):
        if not self.references:
            return None
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        points, descriptors = self.orb.detectAndCompute(gray, None)
        if descriptors is None or len(points) < 12:
            return None
        for name, shape, ref_points, ref_descriptors in self.references:
            pairs = self.matcher.knnMatch(ref_descriptors, descriptors, k=2)
            good = [a for pair in pairs if len(pair) == 2 for a, b in [pair] if a.distance < 0.72 * b.distance]
            if len(good) < 12:
                continue
            source = np.float32([ref_points[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            target = np.float32([points[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            matrix, mask = cv2.findHomography(source, target, cv2.RANSAC, 3.0)
            if matrix is None or mask is None or int(mask.sum()) < 10:
                continue
            h, w = shape[:2]
            corners = cv2.perspectiveTransform(np.float32([[[0, 0]], [[w, 0]], [[w, h]], [[0, h]]]), matrix)
            area = abs(cv2.contourArea(corners))
            if 0.35 * image.shape[0] * image.shape[1] <= area <= 1.5 * image.shape[0] * image.shape[1] \
                    and cv2.isContourConvex(corners.astype(np.int32)):
                return name
        return None

    def detect(self, frame, person_box, faces=()):
        x1, y1, x2, y2 = map(int, person_box[:4])
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(width, x2), min(height, y2)
        y2 = min(y2, y1 + int((y2 - y1) * 0.72))
        if x2 <= x1 or y2 <= y1:
            return []
        region = frame[y1:y2, x1:x2]
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        edges = cv2.Canny(gray, 45, 130)
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        minimum = int(self.settings.get('minimum_size', 48))
        tolerance = float(self.settings.get('aspect_tolerance', 0.55))
        sharp_min = float(self.settings.get('sharpness_threshold', 35.0))
        result = []
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:60]:
            perimeter = cv2.arcLength(contour, True)
            polygon = cv2.approxPolyDP(contour, 0.025 * perimeter, True)
            if len(polygon) != 4 or not cv2.isContourConvex(polygon):
                continue
            area = cv2.contourArea(polygon)
            if area < minimum * minimum or area > 0.55 * region.shape[0] * region.shape[1]:
                continue
            crop = _warp(region, polygon)
            if crop is None:
                continue
            ch, cw = crop.shape[:2]
            if min(ch, cw) < minimum:
                continue
            aspect = max(ch, cw) / min(ch, cw)
            if abs(aspect - 1.58) > tolerance:
                continue
            points = polygon.reshape(4, 2) + np.array([x1, y1])
            bx1, by1 = points.min(axis=0)
            bx2, by2 = points.max(axis=0)
            if any((max(0, min(bx2, prior['box'][2]) - max(bx1, prior['box'][0])) *
                    max(0, min(by2, prior['box'][3]) - max(by1, prior['box'][1]))) /
                   max(1, (bx2 - bx1) * (by2 - by1)) > 0.75 for prior in result):
                continue
            if any(max(0, min(bx2, f[2]) - max(bx1, f[0])) *
                   max(0, min(by2, f[3]) - max(by1, f[1])) > 0.15 * area for f in faces):
                continue
            if bx1 <= x1 + 1 or by1 <= y1 + 1 or bx2 >= x2 - 1 or by2 >= y2 - 1:
                continue
            sharpness = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())
            brightness = float(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).mean())
            usable = sharpness >= sharp_min and 30 <= brightness <= 225
            matched = self._match(crop) if usable and self.settings.get('mode') == 'reference' else None
            status = ('Reference Matched' if matched else 'Card Candidate Detected'
                      if usable else 'Card Requires Review')
            result.append(dict(box=(int(bx1), int(by1), int(bx2), int(by2), 0.8),
                               corners=points.tolist(), image=crop, status=status,
                               reference=matched, sharpness=sharpness, brightness=brightness))
            if len(result) >= 3:
                break
        return result
