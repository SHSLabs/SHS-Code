package org.shslab.shscode

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp

/** Just the extra glyphs we use, so debug builds don't ship the extended icon library. */
internal object Glyphs {
    private fun outline(path: String, mirror: Boolean = false) = ImageVector.Builder(
        defaultWidth = 24.dp, defaultHeight = 24.dp, viewportWidth = 24f, viewportHeight = 24f,
        autoMirror = mirror,
    ).addPath(PathParser().parsePathString(path).toNodes(), stroke = SolidColor(Color.Black),
        strokeLineWidth = 1.8f, strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round).build()

    private const val folderPath = "M2 7V5Q2 4 3 4H9L12 7H21Q22 7 22 8V19Q22 20 21 20H3Q2 20 2 19Z"
    private const val filePath = "M5 2H14L19 7V22H5ZM14 2V7H19"
    val folder = outline(folderPath)
    val newFolder = outline(folderPath + "M9 13H15M12 10V16")
    val document = outline(filePath + "M9 12H15M9 16H15")
    val newDocument = outline(filePath + "M9 14H15M12 11V17")
    val code = outline("M7 6L2 12L7 18M17 6L22 12L17 18M14 4L10 20")
    val chat = outline("M3 21V5Q3 3 5 3H19Q21 3 21 5V15Q21 17 19 17H8ZM7 8H17M7 12H14")
    val shell = outline("M2 5H22V19H2ZM6 9L9 12L6 15M13 15H18")
    val history = outline("M3 5V10H8M3 10A9 9 0 1 1 4 17M12 7V12L16 14")
    val enter = outline("M20 5V14H4M9 9L4 14L9 19", true)
    val insert = outline("M6 16V6H16M6 6L18 18", true)
    val audio = outline("M3 9H7L12 5V19L7 15H3ZM16 9Q19 12 16 15M19 6Q25 12 19 18", true)
    val clip = outline("M8 13L15 6Q19 3 19 8L10 17Q6 20 5 16Q4 14 6 12L15 3M21 10L12 19Q7 24 3 19Q0 15 4 10L11 3")
    val microphone = outline("M9 5A3 3 0 0 1 15 5V11A3 3 0 0 1 9 11ZM5 10V11A7 7 0 0 0 19 11V10M12 18V22M9 22H15")
}
