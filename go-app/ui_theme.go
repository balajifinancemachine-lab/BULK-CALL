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
			return color.RGBA{11, 16, 32, 255}
		case theme.ColorNameOverlayBackground, theme.ColorNameMenuBackground:
			return color.RGBA{17, 24, 44, 255}
		case theme.ColorNameInputBackground:
			return color.RGBA{15, 23, 42, 255}
		case theme.ColorNameButton:
			return color.RGBA{28, 39, 66, 255}
		case theme.ColorNameHover:
			return color.RGBA{45, 62, 102, 255}
		case theme.ColorNamePrimary:
			return color.RGBA{99, 102, 241, 255}
		case theme.ColorNameSuccess:
			return color.RGBA{16, 185, 129, 255}
		case theme.ColorNameWarning:
			return color.RGBA{245, 158, 11, 255}
		case theme.ColorNameError:
			return color.RGBA{244, 63, 94, 255}
		case theme.ColorNameForeground:
			return color.RGBA{241, 245, 249, 255}
		case theme.ColorNameDisabled:
			return color.RGBA{203, 213, 225, 255}
		case theme.ColorNamePlaceHolder:
			return color.RGBA{148, 163, 184, 255}
		case theme.ColorNameSeparator:
			return color.RGBA{46, 61, 94, 255}
		}
		return theme.DefaultTheme().Color(n, theme.VariantDark)
	}
	switch n {
	case theme.ColorNameBackground:
		return color.RGBA{244, 246, 251, 255}
	case theme.ColorNamePrimary:
		return color.RGBA{99, 102, 241, 255}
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
		return 13
	case theme.SizeNamePadding:
		return 8
	case theme.SizeNameInnerPadding:
		return 10
	case theme.SizeNameInputRadius, theme.SizeNameSelectionRadius:
		return 10
	}
	return theme.DefaultTheme().Size(n)
}