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
			return color.RGBA{9, 14, 26, 255}
		case theme.ColorNameOverlayBackground, theme.ColorNameMenuBackground:
			return color.RGBA{17, 24, 44, 255}
		case theme.ColorNameInputBackground:
			return color.RGBA{19, 28, 51, 255}
		case theme.ColorNameButton:
			return color.RGBA{36, 51, 84, 255}
		case theme.ColorNameHover:
			return color.RGBA{50, 72, 120, 255}
		case theme.ColorNamePressed:
			return color.RGBA{65, 93, 153, 255}
		case theme.ColorNamePrimary:
			return color.RGBA{99, 102, 241, 255}
		case theme.ColorNameFocus:
			return color.RGBA{129, 140, 248, 255}
		case theme.ColorNameSuccess:
			return color.RGBA{16, 185, 129, 255}
		case theme.ColorNameWarning:
			return color.RGBA{245, 158, 11, 255}
		case theme.ColorNameError:
			return color.RGBA{244, 63, 94, 255}
		case theme.ColorNameForeground:
			return color.RGBA{248, 250, 252, 255}
		case theme.ColorNameDisabled:
			return color.RGBA{203, 213, 225, 255}
		case theme.ColorNamePlaceHolder:
			return color.RGBA{148, 163, 184, 255}
		case theme.ColorNameSeparator:
			return color.RGBA{46, 61, 94, 255}
		case theme.ColorNameScrollBar:
			return color.RGBA{71, 85, 105, 190}
		}
		return theme.DefaultTheme().Color(n, theme.VariantDark)
	}
	switch n {
	case theme.ColorNameBackground:
		return color.RGBA{244, 246, 251, 255}
	case theme.ColorNameInputBackground:
		return color.RGBA{255, 255, 255, 255}
	case theme.ColorNamePrimary:
		return color.RGBA{79, 70, 229, 255}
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
		return 20
	case theme.SizeNameSubHeadingText:
		return 15
	case theme.SizeNameCaptionText:
		return 11.5
	case theme.SizeNamePadding:
		return 10
	case theme.SizeNameInnerPadding:
		return 12
	case theme.SizeNameInputRadius, theme.SizeNameSelectionRadius:
		return 12
	case theme.SizeNameScrollBar:
		return 10
	}
	return theme.DefaultTheme().Size(n)
}