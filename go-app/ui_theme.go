package main

import (
	"image/color"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/theme"
)

type htmlLikeTheme struct{ dark bool }

func (m htmlLikeTheme) Color(n fyne.ThemeColorName, v fyne.ThemeVariant) color.Color {
	if m.dark {
		switch n {
		case theme.ColorNameBackground:
			return color.RGBA{12, 16, 28, 255}
		case theme.ColorNameOverlayBackground, theme.ColorNameMenuBackground:
			return color.RGBA{20, 27, 45, 255}
		case theme.ColorNameInputBackground:
			return color.RGBA{22, 31, 52, 255}
		case theme.ColorNameButton:
			return color.RGBA{38, 52, 86, 255}
		case theme.ColorNameHover:
			return color.RGBA{56, 76, 124, 255}
		case theme.ColorNamePressed:
			return color.RGBA{72, 98, 158, 255}
		case theme.ColorNamePrimary:
			return color.RGBA{109, 106, 248, 255}
		case theme.ColorNameFocus:
			return color.RGBA{147, 145, 255, 255}
		case theme.ColorNameSuccess:
			return color.RGBA{16, 198, 138, 255}
		case theme.ColorNameWarning:
			return color.RGBA{251, 174, 40, 255}
		case theme.ColorNameError:
			return color.RGBA{248, 82, 110, 255}
		case theme.ColorNameForeground:
			return color.RGBA{248, 250, 252, 255}
		case theme.ColorNameDisabled:
			return color.RGBA{214, 224, 236, 255}
		case theme.ColorNamePlaceHolder:
			return color.RGBA{156, 172, 196, 255}
		case theme.ColorNameSeparator:
			return color.RGBA{52, 68, 104, 255}
		case theme.ColorNameScrollBar:
			return color.RGBA{99, 118, 160, 185}
		}
		return theme.DefaultTheme().Color(n, theme.VariantDark)
	}
	switch n {
	case theme.ColorNameBackground:
		return color.RGBA{246, 247, 252, 255}
	case theme.ColorNameInputBackground:
		return color.RGBA{255, 255, 255, 255}
	case theme.ColorNamePrimary:
		return color.RGBA{88, 80, 236, 255}
	case theme.ColorNameDisabled:
		return color.RGBA{51, 65, 85, 255}
	}
	return theme.DefaultTheme().Color(n, theme.VariantLight)
}

func (m htmlLikeTheme) Font(s fyne.TextStyle) fyne.Resource    { return theme.DefaultTheme().Font(s) }
func (m htmlLikeTheme) Icon(n fyne.ThemeIconName) fyne.Resource { return theme.DefaultTheme().Icon(n) }

func (m htmlLikeTheme) Size(n fyne.ThemeSizeName) float32 {
	switch n {
	case theme.SizeNameText:
		return 13.5
	case theme.SizeNameHeadingText:
		return 21
	case theme.SizeNameSubHeadingText:
		return 15.5
	case theme.SizeNameCaptionText:
		return 11.5
	case theme.SizeNamePadding:
		return 11
	case theme.SizeNameInnerPadding:
		return 13
	case theme.SizeNameInputRadius, theme.SizeNameSelectionRadius:
		return 14
	case theme.SizeNameScrollBar:
		return 10
	}
	return theme.DefaultTheme().Size(n)
}