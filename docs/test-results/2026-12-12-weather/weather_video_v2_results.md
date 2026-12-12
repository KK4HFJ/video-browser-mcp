# Video results: weather_video_v2

| | |
|---|---|
| Video ID | `4594ce73d0` |
| Duration | 08:30 |
| Resolution | 1920×1080 |
| Transcript | Whisper (CPU), auto-detected English, 163 segments |
| Date | 2026-12-12 |

## Time to find "weather"

| Step | Time |
|---|---|
| Transcription (job `5e609721`) | **About 6 to 10 minutes.** Started about 1:58 PM. Still running when checked at 2:04 PM, done when checked at 2:07:46 PM. |
| Full-text search for "weather" | Under a second, once the transcript existed |
| Where it is first spoken in the video | **00:00**, the opening line |

Nearly all of the time went to transcription. The server's job status has no start or end times, so the transcription time is a range from my checks, not an exact measurement.

The first three transcription attempts (jobs `3225b2a5`, `7f76dbfa`, `67e243cf`) failed straight away with a server error: `open() got an unexpected keyword argument 'metadata_errors'`. The fourth attempt worked without any changes on my side.

## Search hits for "weather" (17)

| Time | Line |
|---|---|
| 00:00 | This is a **weather** station panel running on my laptop. |
| 00:35 | On a homestead, the **weather** decides a lot of the day. |
| 01:27 | The one we want is called **weather**. |
| 01:30 | So type Python-m panelworks-example **weather** and press enter. |
| 01:51 | If you haven't told it where you are, it shows the **weather** for Nashville. |
| 02:28 | In the same command prompt, type set **weather** underscore lat equals 36.55 and press enter. |
| 02:37 | Then set **weather** underscore lawn equals minus 85.50 and enter. |
| 03:48 | …the as of time and sunrise and sunset are in the **weather** locations time zone. |
| 04:52 | You'll see dollar sign, curly brace, **weather** underscore LAT in there. |
| 04:57 | That means use your **weather** underscore LAT setting if you have one, and if you don't, use 36.16. |
| 05:47 | There is some code in **weather**.py, and most of it is a lookup table. |
| 05:53 | OpenMETIO sends the sky condition as a number, a WMO **weather** code. |
| 06:54 | A **weather** panel that quietly stopped updating is worse than no panel at all… |
| 07:09 | You don't have to wait for bad **weather** to see the alarms work. |
| 07:16 | Open a second command prompt and type Python-m, Panelworks-dashsimulator-**weather**. |
| 07:27 | Back in the first window, set **weather** underscore URL to the local address on screen… |
| 08:04 | So that's a working **weather** panel for the price of a PIP install. |

Whisper got some words wrong: "lawn" should be LON, "OpenMedia" and "OpenMETIO" should be Open-Meteo, and "dashsimulator" should be `--simulator`.

## Best hit: 00:00

I picked this one because it's the first mention and it says what the video is about.

Transcript from 00:00 to 00:45:

> **[00:00] This is a weather station panel running on my laptop.**
> [00:03] It shows temperature, wind, humidity, and barometric pressure, today's high and low, sunrise and sunset, and it sounds an alarm for a hard freeze or high wind.
> [00:13] There's no station hardware on a mast for this one, and there's no API key.
> [00:18] The data comes from OpenMedia, which is free.
> [00:21] The panel is built in PanelWorks, a visual basic style form builder I wrote for Python.
> [00:26] By the end of this video, you'll have the same panel running for your own location, and you'll know how it's put together so you can change it.
> [00:35] On a homestead, the weather decides a lot of the day.
> [00:38] Do the waterlines need protecting tonight?
> [00:41] Is it worth starting a job outside?
> [00:43] I wanted that on one screen, without paying for a service and without building a station first.

### Frame at 00:01

![Frame at 00:01](weather_hit_00-01.jpg)

The "Weather - Open-Meteo" panel over a coastal sunset wallpaper. It shows 56.4 °F, overcast, feels like 55 °F. The wind gauge reads 5 mph from the E, gusts 7 mph. Humidity is 86% and pressure is 30.00 inHg. Today's high is 67 and low is 55. Sunrise is 6:39 AM and sunset 4:26 PM. Below is a temperature chart, and the alert bar reads "Weather alerts · No alarms – All normal".

## 4×4 contact sheet

![Contact sheet](contact_sheet_4x4.jpg)

| Time | What's on screen |
|---|---|
| 00:15–00:47 | The finished panel, then a close-up of the alerts bar ("All normal") |
| 01:19–01:51 | `panelworks --example` list, then the weather example started from the command line |
| 02:23–02:55 | Location found on Google Maps, `WEATHER_LAT` and `WEATHER_LON` set, panel restarted |
| 03:27–03:59 | Close-ups of the wind gauge and the temperature/feels-like chart |
| 04:30–05:02 | Form designer with the property inspector and the WebRequest URL |
| 05:34–06:06 | `wx.Fill` mapping dialog (`temp -> segTemp.Value`, …) and the `weather.py` code |
| 06:38 | Alarms setup in the designer |
| 07:10–07:42 | Local Open-Meteo simulator on port 5023, panel showing a thunderstorm alert |
| 08:14 | Live panel at the end |
